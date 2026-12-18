import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from exceptions.auth import EmailNotVerifiedError
from models import User
from services.auth import google_oauth2_service
from services.auth.google_oauth2_service import GoogleOAuth2Service


def _repository() -> AsyncMock:
    """사용자 upsert 결과를 고정한 인증 레포지토리 대역."""
    repository = AsyncMock()
    repository.upsert_user.return_value = User(
        id=1, google_sub="sub-1", email="a@b.com"
    )
    return repository


def _run_callback(repository: AsyncMock, userinfo: dict) -> object:
    """구글 토큰 교환을 대역으로 바꾸고 callback 실행."""
    google = MagicMock()
    google.authorize_access_token = AsyncMock(return_value={"userinfo": userinfo})
    with patch.object(google_oauth2_service.oauth, "google", google, create=True):
        result = asyncio.run(
            GoogleOAuth2Service(repository).callback(MagicMock(), AsyncMock())
        )
    return result


def test_callback_success_with_verified_email():
    """
    구글 콜백 처리(성공) - email_verified=True

    입력 데이터
        - userinfo: sub=sub-1, email=a@b.com, email_verified=True

    예상 출력 데이터
        - 사용자 upsert 1회, 세션 생성 1회, 세션 토큰 반환
    """
    repository = _repository()

    result = _run_callback(
        repository, {"sub": "sub-1", "email": "a@b.com", "email_verified": True}
    )

    repository.upsert_user.assert_awaited_once()
    repository.create_google_session.assert_awaited_once()
    assert result.token


def test_callback_failed_with_unverified_email():
    """
    구글 콜백 처리(실패) - email_verified=False

    입력 데이터
        - userinfo: email_verified=False

    예상 출력 데이터
        - EmailNotVerifiedError(403), 사용자/세션 생성 없음
    """
    repository = _repository()

    with pytest.raises(EmailNotVerifiedError) as exc_info:
        _run_callback(
            repository, {"sub": "sub-1", "email": "a@b.com", "email_verified": False}
        )

    assert exc_info.value.status_code == 403
    repository.upsert_user.assert_not_awaited()
    repository.create_google_session.assert_not_awaited()


def test_callback_failed_with_missing_email_verified_claim():
    """
    구글 콜백 처리(실패) - email_verified 클레임 누락 또는 문자열 "true"

    입력 데이터
        - userinfo: email_verified 없음 / email_verified="true"

    예상 출력 데이터
        - 두 경우 모두 EmailNotVerifiedError(엄격히 True만 허용), 사용자 생성 없음
    """
    repository = _repository()
    for userinfo in (
        {"sub": "sub-1", "email": "a@b.com"},
        {"sub": "sub-1", "email": "a@b.com", "email_verified": "true"},
    ):
        with pytest.raises(EmailNotVerifiedError):
            _run_callback(repository, userinfo)

    repository.upsert_user.assert_not_awaited()
