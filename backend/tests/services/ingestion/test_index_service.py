import asyncio
from unittest.mock import ANY, AsyncMock

import pytest

from schemes.dto.document import RawPoint
from schemes.events import ChunkEmbeddedEvent
from services.ingestion.index_service import IndexService


def _embedded_event() -> ChunkEmbeddedEvent:
    """문서 doc1(총 3청크)의 첫 청크 c1 임베딩 완료 이벤트 생성."""
    return ChunkEmbeddedEvent(
        document_id="doc1",
        collection_name="docs",
        filename="a.txt",
        chunk_id="c1",
        chunk_index=0,
        text="hello",
        total_chunks=3,
        created_at="2026-07-03T00:00:00+00:00",
        dense=[1.0, 2.0, 3.0],
        dense_vector_name="dense",
        sparse_indices=[1],
        sparse_values=[0.5],
        sparse_vector_name="sparse",
        embedding_model="BAAI/bge-m3",
        embedding_tokens=5,
    )


@pytest.fixture
def service(qdrant_repository, status_repository, log_repository) -> IndexService:
    """대역 의존성으로 만든 적재 서비스."""
    return IndexService(
        qdrant_repository=qdrant_repository,
        document_status_repository=status_repository,
        log_repository=log_repository,
    )


def _handle(service: IndexService) -> None:
    """청크 c1 이벤트 처리 동기 실행."""
    asyncio.run(service.handle(AsyncMock(), _embedded_event()))


def test_handle_success_with_point_upserted_before_completion(
    service, qdrant_repository, status_repository, log_repository
):
    """
    청크 적재(성공) - 아직 미완료 문서는 upsert와 진행도만 갱신

    입력 데이터
        - increment_indexed = (2, 3)(3개 중 2개 완료)

    예상 출력 데이터
        - chunk_id c1로 멱등 upsert(dense 이름, sparse, payload embedding_tokens 5)
        - 성공 이력 미기록, 토큰 재집계 조회 없음
    """
    status_repository.increment_indexed.return_value = (2, 3)

    _handle(service)

    qdrant_repository.upsert_points.assert_awaited_once()
    collection, points = qdrant_repository.upsert_points.await_args.args
    assert collection == "docs"
    assert points[0].id == "c1"
    assert points[0].dense_vector_name == "dense"
    assert points[0].sparse is not None
    assert points[0].payload["embedding_tokens"] == 5
    log_repository.create_document_manage_log.assert_not_awaited()
    qdrant_repository.scroll_points.assert_not_awaited()


def test_handle_success_with_success_log_on_last_chunk(
    service, qdrant_repository, status_repository, log_repository
):
    """
    청크 적재(성공) - 마지막 청크면 Qdrant에서 토큰 합을 다시 읽어 성공 이력 기록

    입력 데이터
        - increment_indexed = (3, 3), 성공 이력 없음, 상태 레코드 없음(started_at = 현재)
        - 청크 payload 토큰 5, 7, 누락(0 취급)

    예상 출력 데이터
        - scroll_points("docs", document_id="doc1") 1회
        - 성공 이력 1건(chunk_count 3, embedding_tokens 12, 모델명 포함)
    """
    status_repository.increment_indexed.return_value = (3, 3)
    status_repository.get.return_value = None
    log_repository.has_insert_success_log.return_value = False
    qdrant_repository.scroll_points.return_value = [
        RawPoint(id="c1", payload={"embedding_tokens": 5}),
        RawPoint(id="c2", payload={"embedding_tokens": 7}),
        RawPoint(id="c3", payload={}),
    ]

    _handle(service)

    qdrant_repository.scroll_points.assert_awaited_once_with("docs", document_id="doc1")
    log_repository.create_document_manage_log.assert_awaited_once()
    kwargs = log_repository.create_document_manage_log.await_args.kwargs
    assert kwargs["status"] == "success"
    assert kwargs["chunk_count"] == 3
    assert kwargs["document_id"] == "doc1"
    assert kwargs["embedding_tokens"] == 12
    assert kwargs["embedding_model"] == "BAAI/bge-m3"


def test_handle_success_with_success_log_already_recorded(
    service, qdrant_repository, status_repository, log_repository
):
    """
    청크 적재(성공) - 마지막 청크 이벤트 재전송(중복 처리)에도 성공 이력은 1건

    입력 데이터
        - increment_indexed = (4, 3)(재처리로 total 초과), 성공 이력 이미 있음

    예상 출력 데이터
        - has_insert_success_log(doc1) 확인, 이력 추가·토큰 재집계 없음
    """
    status_repository.increment_indexed.return_value = (4, 3)
    log_repository.has_insert_success_log.return_value = True

    _handle(service)

    log_repository.has_insert_success_log.assert_awaited_once_with(ANY, "doc1")
    log_repository.create_document_manage_log.assert_not_awaited()
    qdrant_repository.scroll_points.assert_not_awaited()
