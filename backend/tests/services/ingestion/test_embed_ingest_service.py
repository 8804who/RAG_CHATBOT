import asyncio
from unittest.mock import AsyncMock

import pytest

from models import DocumentStatus
from schemes.dto.embedding import EmbeddingResult, SparseVector
from schemes.events import TOPIC_CHUNKS_EMBED, ChunkEmbeddedEvent, DocumentParsedEvent
from services.ingestion.embed_ingest_service import EmbedIngestService

MODEL = "BAAI/bge-m3"


def _parsed_event(
    chunk_index: int = 0, with_sparse: bool = True
) -> DocumentParsedEvent:
    """문서 doc1(총 2청크)의 청크 c1 파싱 이벤트 생성."""
    return DocumentParsedEvent(
        document_id="doc1",
        collection_name="docs",
        filename="a.txt",
        chunk_id="c1",
        chunk_index=chunk_index,
        text="hello",
        total_chunks=2,
        embedding_model=MODEL,
        dense_vector_name="dense",
        sparse_vector_name="sparse" if with_sparse else None,
        with_sparse=with_sparse,
    )


@pytest.fixture
def service(embedding_service, status_repository, kafka_producer) -> EmbedIngestService:
    """대역 의존성으로 만든 임베딩 단계 서비스."""
    return EmbedIngestService(
        embedding_service=embedding_service,
        document_status_repository=status_repository,
        kafka_producer=kafka_producer,
    )


def _published_event(kafka_producer: AsyncMock) -> ChunkEmbeddedEvent:
    """마지막으로 발행된 chunks.embed 이벤트 역직렬화."""
    return ChunkEmbeddedEvent.from_bytes(
        kafka_producer.publish.await_args.kwargs["value"]
    )


def test_handle_success_with_sparse_publishes_embedded(
    service, embedding_service, status_repository, kafka_producer
):
    """
    청크 임베딩(성공) - 첫 청크를 dense+sparse로 임베딩해 chunks.embed 발행

    입력 데이터
        - chunk_index 0, with_sparse True, 임베딩 결과 dense [1, 2, 3] + sparse, 토큰 7

    예상 출력 데이터
        - 문서 상태 EMBEDDING 전환 1회, chunks.embed 발행 1회
        - 이벤트에 dense·sparse, 모델명(비용 집계용), 토큰 7, created_at
    """
    embedding_service.embed_documents.return_value = (
        [EmbeddingResult(dense=[1.0, 2.0, 3.0], sparse=SparseVector([1], [0.5]))],
        7,
    )

    asyncio.run(service.handle(AsyncMock(), _parsed_event(chunk_index=0)))

    status_repository.set_status.assert_awaited_once()
    assert status_repository.set_status.await_args.args[2] == DocumentStatus.EMBEDDING
    kafka_producer.publish.assert_awaited_once()
    assert kafka_producer.publish.await_args.args[0] == TOPIC_CHUNKS_EMBED
    embedded = _published_event(kafka_producer)
    assert embedded.dense == [1.0, 2.0, 3.0]
    assert embedded.sparse_indices == [1]
    assert embedded.sparse_values == [0.5]
    assert embedded.embedding_model == MODEL
    assert embedded.embedding_tokens == 7
    assert embedded.created_at


def test_handle_success_with_sparse_disabled(
    service, embedding_service, status_repository, kafka_producer
):
    """
    청크 임베딩(성공) - sparse 비활성 컬렉션의 두 번째 청크

    입력 데이터
        - chunk_index 1, with_sparse False, 임베딩 결과 dense만, 토큰 None

    예상 출력 데이터
        - 상태 전환 없음(첫 청크만), 이벤트 sparse 필드 None
    """
    embedding_service.embed_documents.return_value = (
        [EmbeddingResult(dense=[1.0, 2.0, 3.0], sparse=None)],
        None,
    )

    asyncio.run(
        service.handle(AsyncMock(), _parsed_event(chunk_index=1, with_sparse=False))
    )

    status_repository.set_status.assert_not_awaited()
    embedded = _published_event(kafka_producer)
    assert embedded.sparse_indices is None
    assert embedded.sparse_values is None


def test_handle_failed_with_embedding_error(service, embedding_service, kafka_producer):
    """
    청크 임베딩(실패) - 임베딩 provider 오류(→ 워커 재시도)

    입력 데이터
        - embed_documents가 RuntimeError

    예상 출력 데이터
        - RuntimeError 전파, chunks.embed 발행 없음
    """
    embedding_service.embed_documents.side_effect = RuntimeError("provider down")

    with pytest.raises(RuntimeError):
        asyncio.run(service.handle(AsyncMock(), _parsed_event()))

    kafka_producer.publish.assert_not_awaited()
