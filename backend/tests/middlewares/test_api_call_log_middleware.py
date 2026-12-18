import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from starlette.requests import Request
from starlette.responses import Response

from core.config import config
from core.request_context import api_call_id_var
from middlewares.api_call_log_middleware import ApiCallLogMiddleware, _resolve_user_id

_MODULE = "middlewares.api_call_log_middleware"
_SESSION_COOKIE = f"{config.SESSION_COOKIE_NAME}=tok123"


def _request(path: str = "/api/v1/models", cookie: str | None = None) -> Request:
    """GET 요청 생성(선택적으로 cookie 헤더 포함)."""
    headers = [] if cookie is None else [(b"cookie", cookie.encode())]
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": path,
            "headers": headers,
            "query_string": b"",
        }
    )


@pytest.fixture
def auth_repository(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """
    미들웨어의 DB 세션·인증 저장소를 대역으로 교체

    Returns:
        AsyncMock: 세션 조회에 쓰이는 인증 저장소 대역
    """
    repository = AsyncMock()
    session_cm = MagicMock()
    session_cm.__aenter__ = AsyncMock(return_value=AsyncMock())
    session_cm.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(
        f"{_MODULE}.AsyncSessionLocal", MagicMock(return_value=session_cm)
    )
    monkeypatch.setattr(f"{_MODULE}.get_auth_repository", lambda: repository)
    return repository


@pytest.fixture
def resolve_user_id(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """
    dispatch가 쓰는 user_id 조회를 대역으로 교체(기본: 비로그인 None)

    Returns:
        AsyncMock: _resolve_user_id 대역
    """
    fake = AsyncMock(return_value=None)
    monkeypatch.setattr(f"{_MODULE}._resolve_user_id", fake)
    return fake


@pytest.fixture
def middleware() -> ApiCallLogMiddleware:
    """API 호출 로그 미들웨어."""
    return ApiCallLogMiddleware(app=AsyncMock())


def _dispatch(
    middleware: ApiCallLogMiddleware, call_next: AsyncMock, path: str = "/api/v1/models"
) -> Response:
    """미들웨어 dispatch 동기 실행."""
    return asyncio.run(middleware.dispatch(_request(path=path), call_next))


class TestResolveUserId:
    def test_resolve_user_id_success_with_valid_session(self, auth_repository):
        """
        요청자 user_id 조회(성공) - 유효한 세션 쿠키

        입력 데이터
            - 세션 쿠키 tok123, 세션 user_id = 7

        예상 출력 데이터
            - 7
        """
        auth_repository.get_google_session.return_value = SimpleNamespace(user_id=7)

        result = asyncio.run(_resolve_user_id(_request(cookie=_SESSION_COOKIE)))

        assert result == 7

    def test_resolve_user_id_failed_with_no_cookie(self, auth_repository):
        """
        요청자 user_id 조회(실패) - 세션 쿠키 없음

        입력 데이터
            - cookie 헤더 없음

        예상 출력 데이터
            - DB 조회 없이 None
        """
        result = asyncio.run(_resolve_user_id(_request()))

        assert result is None
        auth_repository.get_google_session.assert_not_awaited()

    def test_resolve_user_id_failed_with_expired_session(self, auth_repository):
        """
        요청자 user_id 조회(실패) - 만료/무효 세션(best-effort 조회)

        입력 데이터
            - 세션 쿠키 tok123, 세션 조회 결과 None

        예상 출력 데이터
            - 예외 없이 None
        """
        auth_repository.get_google_session.return_value = None

        result = asyncio.run(_resolve_user_id(_request(cookie=_SESSION_COOKIE)))

        assert result is None


class TestDispatch:
    def test_dispatch_success_with_normal_call(
        self, middleware, resolve_user_id, caplog
    ):
        """
        API 호출 로그(성공) - 2xx 응답

        입력 데이터
            - user_id = 42, call_next 응답 200

        예상 출력 데이터
            - 응답 200, INFO 로그 1건(user_id=42, process_status=success, status_code=200)
        """
        resolve_user_id.return_value = 42
        call_next = AsyncMock(return_value=Response(status_code=200))

        with caplog.at_level(logging.INFO, logger=_MODULE):
            response = _dispatch(middleware, call_next)

        assert response.status_code == 200
        assert len(caplog.records) == 1
        assert caplog.records[0].levelno == logging.INFO
        assert "user_id=42" in caplog.text
        assert "process_status=success" in caplog.text
        assert "status_code=200" in caplog.text

    def test_dispatch_failed_with_4xx_status(self, middleware, resolve_user_id, caplog):
        """
        API 호출 로그(실패) - 4xx 응답

        입력 데이터
            - 비로그인(user_id None), call_next 응답 404

        예상 출력 데이터
            - 응답 404, WARNING 로그(process_status=failed, user_id=None)
        """
        call_next = AsyncMock(return_value=Response(status_code=404))

        with caplog.at_level(logging.INFO, logger=_MODULE):
            response = _dispatch(middleware, call_next)

        assert response.status_code == 404
        assert caplog.records[0].levelno == logging.WARNING
        assert "process_status=failed" in caplog.text
        assert "user_id=None" in caplog.text

    def test_dispatch_failed_with_unhandled_exception(
        self, middleware, resolve_user_id, caplog
    ):
        """
        API 호출 로그(실패) - call_next 미처리 예외

        입력 데이터
            - call_next가 RuntimeError("boom")(예외 핸들러가 처리하지 않은 경우)

        예상 출력 데이터
            - RuntimeError 재발생, 스택트레이스 포함 ERROR 로그(process_status=failed)
        """
        call_next = AsyncMock(side_effect=RuntimeError("boom"))

        with caplog.at_level(logging.INFO, logger=_MODULE):
            with pytest.raises(RuntimeError, match="boom"):
                _dispatch(middleware, call_next)

        assert caplog.records[0].levelno == logging.ERROR
        assert caplog.records[0].exc_info is not None
        assert "process_status=failed" in caplog.text

    def test_dispatch_success_with_api_call_id_visible_during_call_next(
        self, middleware, resolve_user_id
    ):
        """
        API 호출 id 전파(성공) - call_next 실행 중 contextvar 설정

        입력 데이터
            - 정상 요청(call_next 안에서 api_call_id_var 조회)

        예상 출력 데이터
            - call_next 안에서는 api_call_id가 있어 하위 계층 로그에 붙음
            - 응답 후 api_call_id_var는 None으로 리셋
        """
        seen_ids: list[str | None] = []

        async def call_next(request: Request) -> Response:
            seen_ids.append(api_call_id_var.get())
            return Response(status_code=200)

        assert api_call_id_var.get() is None
        _dispatch(middleware, call_next)

        assert seen_ids[0] is not None
        assert api_call_id_var.get() is None

    def test_dispatch_failed_with_api_call_id_reset_after_exception(
        self, middleware, resolve_user_id
    ):
        """
        API 호출 id 전파(실패) - call_next 예외 후에도 contextvar 리셋

        입력 데이터
            - call_next가 RuntimeError("boom")

        예상 출력 데이터
            - RuntimeError 재발생, api_call_id_var는 None(다음 요청으로 새지 않음)
        """
        call_next = AsyncMock(side_effect=RuntimeError("boom"))

        with pytest.raises(RuntimeError, match="boom"):
            _dispatch(middleware, call_next)

        assert api_call_id_var.get() is None

    def test_dispatch_success_with_excluded_path_skipped(
        self, middleware, resolve_user_id, caplog, monkeypatch
    ):
        """
        API 호출 로그(성공) - 헬스체크 등 제외 경로는 기록 생략

        입력 데이터
            - LOG_INFRA_ENDPOINTS = False, GET /health(제외 경로)

        예상 출력 데이터
            - 응답 200, user_id 조회 없음, 로그 없음
        """
        monkeypatch.setattr(config, "LOG_INFRA_ENDPOINTS", False)
        call_next = AsyncMock(return_value=Response(status_code=200))

        with caplog.at_level(logging.INFO, logger=_MODULE):
            response = _dispatch(middleware, call_next, path="/health")

        assert response.status_code == 200
        resolve_user_id.assert_not_called()
        assert caplog.records == []

    def test_dispatch_success_with_excluded_path_logging_enabled(
        self, middleware, resolve_user_id, caplog, monkeypatch
    ):
        """
        API 호출 로그(성공) - 인프라 경로 로그 노출 설정

        입력 데이터
            - LOG_INFRA_ENDPOINTS = True, GET /metrics

        예상 출력 데이터
            - 제외 경로여도 API 호출 완료 로그 1건 기록
        """
        monkeypatch.setattr(config, "LOG_INFRA_ENDPOINTS", True)
        call_next = AsyncMock(return_value=Response(status_code=200))

        with caplog.at_level(logging.INFO, logger=_MODULE):
            _dispatch(middleware, call_next, path="/metrics")

        assert len(caplog.records) == 1
        assert "GET /metrics" in caplog.records[0].getMessage()
