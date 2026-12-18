import asyncio
from unittest.mock import AsyncMock

import pytest

from exceptions.document import (
    CollectionMetaNotFoundError,
    DenseVectorNotConfiguredError,
)
from models import CollectionMeta
from schemes.dto.embedding import EmbeddingResult, SparseVector
from schemes.dto.retrieval import RetrievedPoint
from services.retrieval.retrieval_service import RetrievalService


@pytest.fixture
def qdrant_repository() -> AsyncMock:
    """Qdrant 저장소 대역."""
    return AsyncMock()


@pytest.fixture
def collection_meta_repository() -> AsyncMock:
    """컬렉션 docs → BAAI/bge-m3 매핑을 돌려주는 메타 저장소 대역."""
    repository = AsyncMock()
    repository.get_collection_metadata.return_value = CollectionMeta(
        collection_name="docs", embedding_model="BAAI/bge-m3", dimension=3
    )
    return repository


@pytest.fixture
def embedding_service() -> AsyncMock:
    """임베딩 서비스 대역."""
    return AsyncMock()


@pytest.fixture
def service(
    qdrant_repository: AsyncMock,
    collection_meta_repository: AsyncMock,
    embedding_service: AsyncMock,
) -> RetrievalService:
    """대역 의존성으로 만든 검색 서비스."""
    return RetrievalService(
        qdrant_repository=qdrant_repository,
        collection_meta_repository=collection_meta_repository,
        embedding_service=embedding_service,
    )


def _retrieve(service: RetrievalService) -> list:
    """컬렉션 docs에서 "질문" 검색 동기 실행."""
    return asyncio.run(service.retrieve(AsyncMock(), "docs", "질문"))


def test_retrieve_success_with_hybrid_search(
    service, qdrant_repository, embedding_service, collection_detail
):
    """
    문서 검색(성공) - 컬렉션에 dense+sparse가 모두 있으면 하이브리드 검색

    입력 데이터
        - 컬렉션 docs(dense + sparse), query = "질문", 검색 결과 1건

    예상 출력 데이터
        - 청크 1건(chunk_id c1, document_id d1)
        - embed_query(with_sparse=True), search(sparse_vector_name="sparse")
    """
    qdrant_repository.get_collection.return_value = collection_detail()
    qdrant_repository.search.return_value = [
        RetrievedPoint(
            id="c1",
            score=0.8,
            payload={
                "document_id": "d1",
                "filename": "a.txt",
                "chunk_index": 0,
                "text": "hello",
            },
        )
    ]
    embedding_service.embed_query.return_value = EmbeddingResult(
        dense=[0.1, 0.2, 0.3], sparse=SparseVector(indices=[1], values=[1.0])
    )

    result = _retrieve(service)

    assert len(result) == 1
    assert result[0].chunk_id == "c1"
    assert result[0].document_id == "d1"
    embedding_service.embed_query.assert_awaited_once_with(
        "BAAI/bge-m3", "질문", with_sparse=True
    )
    assert qdrant_repository.search.call_args.kwargs["sparse_vector_name"] == "sparse"


def test_retrieve_success_with_dense_only_fallback(
    service, qdrant_repository, embedding_service, collection_detail
):
    """
    문서 검색(성공) - sparse vector가 없는 컬렉션은 dense 단독 검색

    입력 데이터
        - 컬렉션 docs(dense만), 검색 결과 없음

    예상 출력 데이터
        - embed_query(with_sparse=False), search(sparse_vector_name=None)
    """
    qdrant_repository.get_collection.return_value = collection_detail(sparse=False)
    qdrant_repository.search.return_value = []
    embedding_service.embed_query.return_value = EmbeddingResult(
        dense=[0.1, 0.2, 0.3], sparse=None
    )

    _retrieve(service)

    embedding_service.embed_query.assert_awaited_once_with(
        "BAAI/bge-m3", "질문", with_sparse=False
    )
    assert qdrant_repository.search.call_args.kwargs["sparse_vector_name"] is None


def test_retrieve_failed_with_missing_collection_meta(
    service, qdrant_repository, collection_meta_repository
):
    """
    문서 검색(실패) - 컬렉션에 임베딩 모델 매핑이 없음

    입력 데이터
        - 컬렉션 메타 조회 결과 None

    예상 출력 데이터
        - raise CollectionMetaNotFoundError, 컬렉션 조회 없음
    """
    collection_meta_repository.get_collection_metadata.return_value = None

    with pytest.raises(CollectionMetaNotFoundError):
        _retrieve(service)

    qdrant_repository.get_collection.assert_not_awaited()


def test_retrieve_failed_with_no_dense_vector_configured(
    service, qdrant_repository, embedding_service, collection_detail
):
    """
    문서 검색(실패) - 컬렉션에 dense vector가 구성되지 않음

    입력 데이터
        - 컬렉션 docs(dense 없음, sparse 없음)

    예상 출력 데이터
        - raise DenseVectorNotConfiguredError, 질의 임베딩 없음
    """
    qdrant_repository.get_collection.return_value = collection_detail(
        dense=False, sparse=False
    )

    with pytest.raises(DenseVectorNotConfiguredError):
        _retrieve(service)

    embedding_service.embed_query.assert_not_awaited()
