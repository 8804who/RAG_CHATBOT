import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from exceptions.document import (
    CollectionMetaNotFoundError,
    DenseVectorNotConfiguredError,
    EmptyDocumentError,
)
from schemes.events import (
    TOPIC_DOCUMENTS_PARSED,
    DocumentParsedEvent,
    DocumentUploadedEvent,
)
from services.ingestion.parser_service import ParserService

MODEL = "BAAI/bge-m3"


def _uploaded_event(content: str = "hello world") -> DocumentUploadedEvent:
    """컬렉션 docs로 올라온 문서 doc1 업로드 이벤트 생성."""
    return DocumentUploadedEvent(
        document_id="doc1",
        collection_name="docs",
        filename="a.txt",
        content=content,
    )


@pytest.fixture
def service(
    qdrant_repository,
    collection_meta_repository,
    status_repository,
    kafka_producer,
    collection_detail,
) -> ParserService:
    """
    대역 의존성으로 만든 파서 서비스

    기본값: 컬렉션 메타 = MODEL, 컬렉션 = dense + sparse.
    """
    collection_meta_repository.get_collection_metadata.return_value = SimpleNamespace(
        embedding_model=MODEL
    )
    qdrant_repository.get_collection.return_value = collection_detail()
    return ParserService(
        qdrant_repository=qdrant_repository,
        collection_meta_repository=collection_meta_repository,
        document_status_repository=status_repository,
        kafka_producer=kafka_producer,
    )


def _published_event(kafka_producer: AsyncMock) -> DocumentParsedEvent:
    """마지막으로 발행된 documents.parsed 이벤트 역직렬화."""
    return DocumentParsedEvent.from_bytes(
        kafka_producer.publish.await_args.kwargs["value"]
    )


def test_handle_success_with_publish_per_chunk(
    service, status_repository, kafka_producer
):
    """
    업로드 문서 파싱(성공) - 청크마다 documents.parsed 발행, 총 청크 수 기록

    입력 데이터
        - content = "hello world"(단일 청크), 컬렉션 dense + sparse

    예상 출력 데이터
        - set_total_chunks(1), documents.parsed 발행 1회
        - 이벤트에 컬렉션 고정 모델·vector 이름 전달(with_sparse True, total_chunks 1)
    """
    asyncio.run(service.handle(AsyncMock(), _uploaded_event()))

    status_repository.set_total_chunks.assert_awaited_once()
    assert status_repository.set_total_chunks.await_args.args[2] == 1
    kafka_producer.publish.assert_awaited_once()
    assert kafka_producer.publish.await_args.args[0] == TOPIC_DOCUMENTS_PARSED
    parsed = _published_event(kafka_producer)
    assert parsed.embedding_model == MODEL
    assert parsed.dense_vector_name == "dense"
    assert parsed.sparse_vector_name == "sparse"
    assert parsed.with_sparse is True
    assert parsed.total_chunks == 1


def test_handle_success_with_dense_only_collection(
    service, qdrant_repository, kafka_producer, collection_detail
):
    """
    업로드 문서 파싱(성공) - sparse vector 없는 컬렉션

    입력 데이터
        - 컬렉션 dense만

    예상 출력 데이터
        - 이벤트 sparse_vector_name None, with_sparse False
    """
    qdrant_repository.get_collection.return_value = collection_detail(sparse=False)

    asyncio.run(service.handle(AsyncMock(), _uploaded_event()))

    parsed = _published_event(kafka_producer)
    assert parsed.sparse_vector_name is None
    assert parsed.with_sparse is False


def test_handle_failed_with_empty_content(service, kafka_producer):
    """
    업로드 문서 파싱(실패) - 청크가 생성되지 않는 빈 내용(→ 워커가 DLQ)

    입력 데이터
        - content = "   "

    예상 출력 데이터
        - raise EmptyDocumentError, 발행 없음
    """
    with pytest.raises(EmptyDocumentError):
        asyncio.run(service.handle(AsyncMock(), _uploaded_event("   ")))

    kafka_producer.publish.assert_not_awaited()


def test_handle_failed_with_missing_collection_meta(
    service, collection_meta_repository, qdrant_repository, kafka_producer
):
    """
    업로드 문서 파싱(실패) - 컬렉션에 임베딩 모델 매핑이 없음

    입력 데이터
        - 컬렉션 메타 조회 결과 None

    예상 출력 데이터
        - raise CollectionMetaNotFoundError, 컬렉션 조회·발행 없음
    """
    collection_meta_repository.get_collection_metadata.return_value = None

    with pytest.raises(CollectionMetaNotFoundError):
        asyncio.run(service.handle(AsyncMock(), _uploaded_event()))

    qdrant_repository.get_collection.assert_not_awaited()
    kafka_producer.publish.assert_not_awaited()


def test_handle_failed_with_no_dense_vector_configured(
    service, qdrant_repository, status_repository, kafka_producer, collection_detail
):
    """
    업로드 문서 파싱(실패) - 컬렉션에 dense vector가 없음

    입력 데이터
        - 컬렉션 dense 없음, sparse 없음

    예상 출력 데이터
        - raise DenseVectorNotConfiguredError, 청크 수 기록·발행 없음
    """
    qdrant_repository.get_collection.return_value = collection_detail(
        dense=False, sparse=False
    )

    with pytest.raises(DenseVectorNotConfiguredError):
        asyncio.run(service.handle(AsyncMock(), _uploaded_event()))

    status_repository.set_total_chunks.assert_not_awaited()
    kafka_producer.publish.assert_not_awaited()
