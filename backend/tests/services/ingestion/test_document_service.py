import asyncio
from unittest.mock import AsyncMock

import pytest

from core.config import config
from exceptions.document import DocumentTooLargeError
from exceptions.vector_db import CollectionNotFoundError
from schemes.dto.document import RawPoint
from schemes.events import TOPIC_DOCUMENTS_UPLOADED, DocumentUploadedEvent
from services.ingestion.document_service import DocumentService


@pytest.fixture
def service(
    qdrant_repository,
    collection_meta_repository,
    kafka_producer,
    status_repository,
    log_repository,
) -> DocumentService:
    """대역 의존성으로 만든 문서 서비스."""
    return DocumentService(
        qdrant_repository=qdrant_repository,
        collection_meta_repository=collection_meta_repository,
        kafka_producer=kafka_producer,
        document_status_repository=status_repository,
        log_repository=log_repository,
    )


def _accept_upload(service: DocumentService) -> object:
    """컬렉션 docs에 a.txt("hello world") 업로드 접수 동기 실행."""
    return asyncio.run(
        service.accept_upload(
            AsyncMock(),
            "docs",
            "a.txt",
            "hello world",
            requester_id=7,
            requester_email="u@e.com",
        )
    )


def _delete_document(service: DocumentService) -> None:
    """컬렉션 docs의 문서 doc1 삭제 동기 실행."""
    asyncio.run(
        service.delete_document(
            AsyncMock(), "docs", "doc1", requester_id=1, requester_email="u@e.com"
        )
    )


def _point(point_id: str, **payload: object) -> RawPoint:
    """payload를 키워드로 받는 RawPoint 생성."""
    return RawPoint(id=point_id, payload=payload)


class TestAcceptUpload:
    def test_accept_upload_success_with_publish_and_record(
        self, service, kafka_producer, status_repository
    ):
        """
        업로드 접수(성공) - 상태 레코드 생성 후 documents.uploaded에 원문 발행

        입력 데이터
            - collection "docs", "a.txt", "hello world", requester_id 7

        예상 출력 데이터
            - 상태 레코드 생성 1회, 같은 document_id를 key로 발행 1회
            - payload = 원문·요청자를 담은 업로드 이벤트, 반환값 = 상태 레코드(임베딩 없음)
        """
        result = _accept_upload(service)

        status_repository.create.assert_awaited_once()
        document_id = status_repository.create.await_args.kwargs["document_id"]
        kafka_producer.publish.assert_awaited_once()
        assert kafka_producer.publish.await_args.args[0] == TOPIC_DOCUMENTS_UPLOADED
        assert kafka_producer.publish.await_args.kwargs["key"] == document_id
        event = DocumentUploadedEvent.from_bytes(
            kafka_producer.publish.await_args.kwargs["value"]
        )
        assert event.document_id == document_id
        assert event.collection_name == "docs"
        assert event.content == "hello world"
        assert event.requester_id == 7
        assert result is status_repository.create.return_value

    def test_accept_upload_failed_with_status_record_error(
        self, service, kafka_producer, status_repository
    ):
        """
        업로드 접수(실패) - 상태 레코드 생성 실패

        입력 데이터
            - status_repository.create가 RuntimeError

        예상 출력 데이터
            - RuntimeError 전파, 발행 없음(추적 불가한 문서가 파이프라인에 들어가지 않음)
        """
        status_repository.create.side_effect = RuntimeError("db down")

        with pytest.raises(RuntimeError):
            _accept_upload(service)

        kafka_producer.publish.assert_not_awaited()

    def test_accept_upload_failed_with_publish_error(
        self, service, kafka_producer, status_repository
    ):
        """
        업로드 접수(실패) - Kafka 발행 실패 시 pending 상태 레코드 정리(KI-131)

        입력 데이터
            - kafka_producer.publish가 RuntimeError

        예상 출력 데이터
            - RuntimeError 그대로 전파
            - 생성했던 document_id의 상태 레코드 삭제(고아 pending 레코드 없음)
        """
        kafka_producer.publish.side_effect = RuntimeError("kafka down")
        db = AsyncMock()

        with pytest.raises(RuntimeError):
            asyncio.run(service.accept_upload(db, "docs", "a.txt", "hello"))

        document_id = status_repository.create.await_args.kwargs["document_id"]
        status_repository.delete.assert_awaited_once_with(db, document_id)

    def test_accept_upload_failed_with_serialized_event_over_max_request_size(
        self, service, kafka_producer, status_repository
    ):
        """
        업로드 접수(실패) - 제어 문자 JSON 이스케이프로 이벤트가 Kafka 상한 초과(KI-130)

        입력 데이터
            - content = "\\x00" * INGEST_CONTENT_MAX_CHARS (글자 수 상한은 통과,
              직렬화 시 글자당 6바이트 → 약 1.5 MB)

        예상 출력 데이터
            - raise DocumentTooLargeError(422), 상태 레코드 생성·발행 모두 없음
        """
        with pytest.raises(DocumentTooLargeError) as exc_info:
            asyncio.run(
                service.accept_upload(
                    AsyncMock(),
                    "docs",
                    "a.txt",
                    "\x00" * config.INGEST_CONTENT_MAX_CHARS,
                )
            )

        assert exc_info.value.status_code == 422
        status_repository.create.assert_not_awaited()
        kafka_producer.publish.assert_not_awaited()

    def test_accept_upload_success_with_ascii_content_at_max_chars(
        self, service, kafka_producer, status_repository
    ):
        """
        업로드 접수(성공) - ASCII 본문이 글자 수 상한(경계값)과 같은 경우

        입력 데이터
            - content = "a" * INGEST_CONTENT_MAX_CHARS (직렬화 약 250 KB)

        예상 출력 데이터
            - 상태 레코드 생성 및 Kafka 발행 각 1회
        """
        asyncio.run(
            service.accept_upload(
                AsyncMock(), "docs", "a.txt", "a" * config.INGEST_CONTENT_MAX_CHARS
            )
        )

        status_repository.create.assert_awaited_once()
        kafka_producer.publish.assert_awaited_once()

    def test_accept_upload_failed_with_collection_not_found(
        self, service, collection_meta_repository, kafka_producer, status_repository
    ):
        """
        업로드 접수(실패) - 존재하지 않는(임베딩 매핑이 없는) 컬렉션

        입력 데이터
            - collection_meta_repository.get_collection_metadata가 None

        예상 출력 데이터
            - CollectionNotFoundError(404), 사용자용 메시지만 노출
            - 상태 레코드 생성 없음, Kafka 발행 없음
        """
        collection_meta_repository.get_collection_metadata.return_value = None

        with pytest.raises(CollectionNotFoundError) as exc_info:
            _accept_upload(service)

        assert exc_info.value.status_code == 404
        assert exc_info.value.message == CollectionNotFoundError.response_message
        collection_meta_repository.get_collection_metadata.assert_awaited_once()
        assert (
            collection_meta_repository.get_collection_metadata.await_args.args[1]
            == "docs"
        )
        status_repository.create.assert_not_awaited()
        kafka_producer.publish.assert_not_awaited()


class TestDeleteDocument:
    def test_delete_document_success_with_audit_log(
        self, service, qdrant_repository, status_repository, log_repository
    ):
        """
        문서 삭제(성공) - Qdrant 청크와 상태 레코드 삭제 후 성공 이력 기록

        입력 데이터
            - collection "docs", document_id "doc1"

        예상 출력 데이터
            - delete_by_document("docs", "doc1"), 상태 레코드 삭제, 성공 이력 1건
        """
        _delete_document(service)

        qdrant_repository.delete_by_document.assert_awaited_once_with("docs", "doc1")
        status_repository.delete.assert_awaited_once()
        log_repository.create_document_manage_log.assert_awaited_once()
        assert (
            log_repository.create_document_manage_log.await_args.kwargs["status"]
            == "success"
        )

    @pytest.mark.parametrize(
        "failing_step",
        ["qdrant_delete", "status_delete"],
        ids=["qdrant_error", "status_record_error"],
    )
    def test_delete_document_failed_with_delete_error(
        self,
        service,
        qdrant_repository,
        status_repository,
        log_repository,
        failing_step,
    ):
        """
        문서 삭제(실패) - Qdrant 청크 삭제 / 상태 레코드 삭제 실패

        입력 데이터
            - delete_by_document 또는 status_repository.delete가 RuntimeError

        예상 출력 데이터
            - RuntimeError 전파, 실패 이력 1건(status = failed)
        """
        failing_mock = {
            "qdrant_delete": qdrant_repository.delete_by_document,
            "status_delete": status_repository.delete,
        }[failing_step]
        failing_mock.side_effect = RuntimeError("down")

        with pytest.raises(RuntimeError):
            _delete_document(service)

        log_repository.create_document_manage_log.assert_awaited_once()
        assert (
            log_repository.create_document_manage_log.await_args.kwargs["status"]
            == "failed"
        )


class TestListDocuments:
    def test_list_documents_success_with_grouping(self, service, qdrant_repository):
        """
        문서 목록 조회(성공) - 같은 document_id의 청크를 한 문서로 묶고 최신순 정렬

        입력 데이터
            - doc1 청크 2개(2026-06-20), doc2 청크 1개(2026-06-21)

        예상 출력 데이터
            - 문서 2건, created_at 최신순(doc2 먼저), doc1 chunk_count 2
        """
        qdrant_repository.scroll_points.return_value = [
            _point(
                "p1",
                document_id="doc1",
                filename="a.txt",
                created_at="2026-06-20T00:00:00",
            ),
            _point(
                "p2",
                document_id="doc1",
                filename="a.txt",
                created_at="2026-06-20T00:00:00",
            ),
            _point(
                "p3",
                document_id="doc2",
                filename="b.txt",
                created_at="2026-06-21T00:00:00",
            ),
        ]

        result = asyncio.run(service.list_documents("docs"))

        assert len(result) == 2
        assert result[0].document_id == "doc2"
        doc1 = next(d for d in result if d.document_id == "doc1")
        assert doc1.chunk_count == 2

    def test_list_documents_success_with_incomplete_payload(
        self, service, qdrant_repository
    ):
        """
        문서 목록 조회(성공) - document_id 없는 포인트 제외, filename 없으면 기본값

        입력 데이터
            - document_id 없는 포인트 1개, filename·created_at 없는 doc1 포인트 1개

        예상 출력 데이터
            - 문서 1건(doc1, filename "(unknown)", created_at None)
        """
        qdrant_repository.scroll_points.return_value = [
            _point("p1", filename="orphan.txt"),
            _point("p2", document_id="doc1"),
        ]

        result = asyncio.run(service.list_documents("docs"))

        assert [(d.document_id, d.filename, d.created_at) for d in result] == [
            ("doc1", "(unknown)", None)
        ]

    def test_list_documents_success_with_empty_collection(
        self, service, qdrant_repository
    ):
        """
        문서 목록 조회(성공) - 포인트가 없는 컬렉션

        입력 데이터
            - scroll_points = []

        예상 출력 데이터
            - 빈 리스트
        """
        qdrant_repository.scroll_points.return_value = []

        assert asyncio.run(service.list_documents("docs")) == []


class TestGetDocumentChunks:
    def test_get_document_chunks_success_with_index_sort(
        self, service, qdrant_repository
    ):
        """
        문서 청크 조회(성공) - chunk_index 오름차순 정렬

        입력 데이터
            - 청크 index 1("second"), index 0("first") 순서로 조회

        예상 출력 데이터
            - [0, 1] 순서, 첫 청크 text "first", 문서 id로 필터 조회
        """
        qdrant_repository.scroll_points.return_value = [
            _point("p2", chunk_index=1, text="second"),
            _point("p1", chunk_index=0, text="first"),
        ]

        result = asyncio.run(service.get_document_chunks("docs", "doc1"))

        assert [c.chunk_index for c in result] == [0, 1]
        assert result[0].text == "first"
        qdrant_repository.scroll_points.assert_awaited_once_with(
            "docs", document_id="doc1"
        )

    def test_get_document_chunks_success_with_missing_payload_fields(
        self, service, qdrant_repository
    ):
        """
        문서 청크 조회(성공) - payload에 chunk_index·text가 없는 포인트

        입력 데이터
            - payload {} 포인트 1개

        예상 출력 데이터
            - chunk_id "p1", chunk_index 0, text ""
        """
        qdrant_repository.scroll_points.return_value = [_point("p1")]

        (chunk,) = asyncio.run(service.get_document_chunks("docs", "doc1"))

        assert (chunk.chunk_id, chunk.chunk_index, chunk.text) == ("p1", 0, "")

    def test_get_document_chunks_success_with_no_chunks(
        self, service, qdrant_repository
    ):
        """
        문서 청크 조회(성공) - 청크가 없는 문서

        입력 데이터
            - scroll_points = []

        예상 출력 데이터
            - 빈 리스트
        """
        qdrant_repository.scroll_points.return_value = []

        assert asyncio.run(service.get_document_chunks("docs", "doc1")) == []
