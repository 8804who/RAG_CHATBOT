from collections.abc import AsyncIterator, Iterator
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from core.config import config
from dependencies.auth import get_current_user
from dependencies.db import get_db_session
from dependencies.services import get_document_service
from exceptions.vector_db import CollectionNotFoundError
from main import app
from models import DocumentProgressStatus, User

_UPLOAD_URL = "/api/v1/collections/docs/documents"
_UPLOAD_BODY = {"filename": "a.txt", "content": "hello world"}


@pytest.fixture
def document_service(requester: User) -> Iterator[AsyncMock]:
    """
    문서 서비스·DB 세션·현재 사용자를 대역으로 바꾼 앱 의존성 등록

    Returns:
        AsyncMock: 문서 서비스 대역(테스트 종료 시 override 해제)
    """
    fake = AsyncMock()

    async def fake_db() -> AsyncIterator[AsyncMock]:
        yield AsyncMock()

    app.dependency_overrides[get_document_service] = lambda: fake
    app.dependency_overrides[get_db_session] = fake_db
    app.dependency_overrides[get_current_user] = lambda: requester
    yield fake
    app.dependency_overrides.clear()


@pytest.fixture
def client() -> TestClient:
    """lifespan 없이 앱에 붙는 테스트 클라이언트."""
    return TestClient(app)


def test_ingest_document_success_with_accepted(client, document_service):
    """
    문서 업로드 접수(성공)

    입력 데이터
        - POST /collections/docs/documents, filename "a.txt", content "hello world"

    예상 출력 데이터
        - 202, document_id·status 반환
        - accept_upload에 컬렉션·문서·요청자(id 1, a@b.com) 전달
    """
    document_service.accept_upload.return_value = DocumentProgressStatus(
        document_id="d1", status="UPLOADED"
    )

    response = client.post(_UPLOAD_URL, json=_UPLOAD_BODY)

    assert response.status_code == 202
    assert response.json() == {"document_id": "d1", "status": "UPLOADED"}
    kwargs = document_service.accept_upload.await_args.kwargs
    assert kwargs["collection_name"] == "docs"
    assert kwargs["filename"] == "a.txt"
    assert kwargs["content"] == "hello world"
    assert kwargs["requester_id"] == 1
    assert kwargs["requester_email"] == "a@b.com"


def test_ingest_document_failed_with_collection_not_found(client, document_service):
    """
    문서 업로드 접수(실패) - 존재하지 않는 컬렉션

    입력 데이터
        - accept_upload가 CollectionNotFoundError(사용자용 메시지)

    예상 출력 데이터
        - 404, detail = 사용자용 메시지(내부 메시지 노출 없음)
    """
    document_service.accept_upload.side_effect = CollectionNotFoundError(
        message=CollectionNotFoundError.response_message,
        code_path="test",
    )

    response = client.post(_UPLOAD_URL, json=_UPLOAD_BODY)

    assert response.status_code == 404
    assert response.json() == {"detail": CollectionNotFoundError.response_message}


def test_ingest_document_failed_with_empty_content(client, document_service):
    """
    문서 업로드 접수(실패) - 빈 본문

    입력 데이터
        - content ""

    예상 출력 데이터
        - 422 요청 검증 실패, accept_upload 호출 없음
    """
    response = client.post(_UPLOAD_URL, json={"filename": "a.txt", "content": ""})

    assert response.status_code == 422
    document_service.accept_upload.assert_not_awaited()


def test_ingest_document_success_with_content_at_max_length(client, document_service):
    """
    문서 업로드 접수(성공) - 본문 길이가 상한과 같음

    입력 데이터
        - content 길이 = INGEST_CONTENT_MAX_CHARS

    예상 출력 데이터
        - 202, accept_upload 1회 호출
    """
    document_service.accept_upload.return_value = DocumentProgressStatus(
        document_id="d1", status="UPLOADED"
    )
    body = {"filename": "a.txt", "content": "a" * config.INGEST_CONTENT_MAX_CHARS}

    response = client.post(_UPLOAD_URL, json=body)

    assert response.status_code == 202
    document_service.accept_upload.assert_awaited_once()


def test_ingest_document_failed_with_content_over_max_length(client, document_service):
    """
    문서 업로드 접수(실패) - 본문 길이가 상한 초과

    입력 데이터
        - content 길이 = INGEST_CONTENT_MAX_CHARS + 1

    예상 출력 데이터
        - 422, 서비스(상태 레코드·Kafka 발행) 호출 없음
    """
    body = {
        "filename": "a.txt",
        "content": "a" * (config.INGEST_CONTENT_MAX_CHARS + 1),
    }

    response = client.post(_UPLOAD_URL, json=body)

    assert response.status_code == 422
    document_service.accept_upload.assert_not_awaited()
