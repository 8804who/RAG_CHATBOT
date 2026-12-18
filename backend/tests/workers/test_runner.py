import asyncio
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock

import pytest

from core.config import config
from schemes.events import DocumentUploadedEvent
from workers.runner import _process_message


def _message(value: bytes, key: bytes | None = b"doc1") -> SimpleNamespace:
    """documents.uploaded 토픽의 Kafka 메시지 대역 생성."""
    return SimpleNamespace(key=key, value=value, topic="documents.uploaded")


def _uploaded_message() -> SimpleNamespace:
    """요청자 7이 컬렉션 docs에 올린 문서 doc1 업로드 메시지 생성."""
    event = DocumentUploadedEvent(
        document_id="doc1",
        collection_name="docs",
        filename="a.txt",
        content="hello",
        requester_id=7,
        requester_email="a@b.com",
    )
    return _message(event.to_bytes(), key=event.document_id.encode())


@pytest.fixture
def send_to_dlq(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """DLQ 발행(Kafka) 대역 등록."""
    fake = AsyncMock()
    monkeypatch.setattr("workers.runner._send_to_dlq", fake)
    return fake


@pytest.fixture
def status_repo() -> AsyncMock:
    """문서 진행 상태 저장소 대역(상태 레코드 없음: started_at은 현재 시각)."""
    repository = AsyncMock()
    repository.get.return_value = None
    return repository


@pytest.fixture
def log_repo() -> AsyncMock:
    """문서 관리 이력 저장소 대역."""
    return AsyncMock()


def _process(
    message: SimpleNamespace,
    handler: AsyncMock,
    status_repo: AsyncMock,
    log_repo: AsyncMock,
) -> None:
    """parsing 단계로 메시지 1건 처리 동기 실행."""
    asyncio.run(
        _process_message(
            message,
            stage="parsing",
            event_type=DocumentUploadedEvent,
            handler=handler,
            status_repository=status_repo,
            log_repository=log_repo,
        )
    )


def test_process_message_failed_with_retries_exhausted(
    monkeypatch, send_to_dlq, status_repo, log_repo
):
    """
    워커 메시지 처리(실패) - 재시도 소진 시 FAILED 표시 + 실패 감사 이력 + DLQ

    입력 데이터
        - INGEST_MAX_RETRIES = 1, handler가 RuntimeError("boom")

    예상 출력 데이터
        - set_failed(doc1, "boom"), 실패 이력 1건(문서·컬렉션·요청자 포함)
        - DLQ 발행 1회(retry_count 1)
    """
    monkeypatch.setattr(config, "INGEST_MAX_RETRIES", 1)
    handler = AsyncMock(side_effect=RuntimeError("boom"))

    _process(_uploaded_message(), handler, status_repo, log_repo)

    status_repo.set_failed.assert_awaited_once_with(ANY, "doc1", "boom")
    log_repo.create_document_manage_log.assert_awaited_once()
    kwargs = log_repo.create_document_manage_log.await_args.kwargs
    assert kwargs["status"] == "failed"
    assert kwargs["document_id"] == "doc1"
    assert kwargs["collection_name"] == "docs"
    assert kwargs["requester_id"] == 7
    send_to_dlq.assert_awaited_once()
    assert send_to_dlq.await_args.kwargs["retry_count"] == 1


def test_process_message_success_with_handler_completed(
    monkeypatch, send_to_dlq, status_repo, log_repo
):
    """
    워커 메시지 처리(성공) - handler 정상 완료

    입력 데이터
        - INGEST_MAX_RETRIES = 3, handler 정상 반환

    예상 출력 데이터
        - handler 1회 호출, FAILED 표시·실패 이력·DLQ 없음
    """
    monkeypatch.setattr(config, "INGEST_MAX_RETRIES", 3)
    handler = AsyncMock(return_value=None)

    _process(_uploaded_message(), handler, status_repo, log_repo)

    handler.assert_awaited_once()
    status_repo.set_failed.assert_not_awaited()
    log_repo.create_document_manage_log.assert_not_awaited()
    send_to_dlq.assert_not_awaited()


def test_process_message_failed_with_undecodable_message(
    send_to_dlq, status_repo, log_repo
):
    """
    워커 메시지 처리(실패) - 역직렬화 불가한 포이즌 메시지

    입력 데이터
        - value = b"not json"

    예상 출력 데이터
        - 재시도 없이 DLQ 격리(retry_count 0, key "doc1"), handler 미호출
        - FAILED 표시·실패 이력 없음(문서 id를 알 수 없음)
    """
    handler = AsyncMock()

    _process(_message(b"not json"), handler, status_repo, log_repo)

    handler.assert_not_awaited()
    send_to_dlq.assert_awaited_once()
    kwargs = send_to_dlq.await_args.kwargs
    assert (kwargs["retry_count"], kwargs["key"]) == (0, "doc1")
    status_repo.set_failed.assert_not_awaited()
    log_repo.create_document_manage_log.assert_not_awaited()
