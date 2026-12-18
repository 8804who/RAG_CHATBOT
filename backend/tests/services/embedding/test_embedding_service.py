import asyncio
from unittest.mock import AsyncMock

import pytest

from clients.embedding.embedding_client import EmbeddingClient
from clients.embedding.sparse_encoder import SparseEncoder
from exceptions.embedding import UnsupportedEmbeddingModelError
from schemes.dto.embedding import (
    DenseEmbedResult,
    RegisteredEmbeddingModel,
    SparseVector,
)
from services.embedding.embedding_service import EmbeddingService
from services.model_registry import EmbeddingModelRegistry

MODEL = "BAAI/bge-m3"


@pytest.fixture
def dense_client() -> AsyncMock:
    """dense 임베딩 client 대역."""
    return AsyncMock(spec=EmbeddingClient)


@pytest.fixture
def sparse_encoder() -> AsyncMock:
    """sparse 인코더 대역."""
    return AsyncMock(spec=SparseEncoder)


@pytest.fixture
def service(dense_client: AsyncMock, sparse_encoder: AsyncMock) -> EmbeddingService:
    """MODEL 1개가 등록된 레지스트리로 만든 임베딩 서비스."""
    info = RegisteredEmbeddingModel(name=MODEL, provider="fastembed", dimension=3)
    registry = EmbeddingModelRegistry(catalog={MODEL: (info, dense_client)})
    return EmbeddingService(embedding_registry=registry, sparse_encoder=sparse_encoder)


class TestEmbedDocuments:
    def test_embed_documents_success_with_sparse(
        self, service, dense_client, sparse_encoder
    ):
        """
        문서 임베딩(성공) - dense(모델별)와 sparse(공통 인코더)를 결합

        입력 데이터
            - texts = ["a", "b"], dense 결과 2건 + 토큰 42, sparse 결과 2건

        예상 출력 데이터
            - 결과 2건(첫 dense [1, 2, 3], sparse indices [1]), 토큰 42(provider 보고값)
        """
        dense_client.embed_documents.return_value = DenseEmbedResult(
            vectors=[[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]], tokens=42
        )
        sparse_encoder.encode_documents.return_value = [
            SparseVector(indices=[1], values=[1.0]),
            SparseVector(indices=[2], values=[2.0]),
        ]

        results, tokens = asyncio.run(service.embed_documents(MODEL, ["a", "b"]))

        assert len(results) == 2
        assert results[0].dense == [1.0, 2.0, 3.0]
        assert results[0].sparse.indices == [1]
        assert tokens == 42
        dense_client.embed_documents.assert_awaited_once_with(["a", "b"])

    def test_embed_documents_success_with_sparse_disabled(
        self, service, dense_client, sparse_encoder
    ):
        """
        문서 임베딩(성공) - with_sparse=False

        입력 데이터
            - texts = ["a"], with_sparse = False, 토큰 None(로컬 모델)

        예상 출력 데이터
            - sparse None, 토큰 None, sparse 인코더 미호출
        """
        dense_client.embed_documents.return_value = DenseEmbedResult(
            vectors=[[1.0, 2.0, 3.0]], tokens=None
        )

        results, tokens = asyncio.run(
            service.embed_documents(MODEL, ["a"], with_sparse=False)
        )

        assert results[0].sparse is None
        assert tokens is None
        sparse_encoder.encode_documents.assert_not_awaited()

    def test_embed_documents_success_with_empty_input(self, service, dense_client):
        """
        문서 임베딩(성공) - 빈 입력

        입력 데이터
            - texts = []

        예상 출력 데이터
            - ([], None), provider 미호출
        """
        results, tokens = asyncio.run(service.embed_documents(MODEL, []))

        assert results == []
        assert tokens is None
        dense_client.embed_documents.assert_not_awaited()


class TestEmbedQuery:
    def test_embed_query_success_with_sparse(
        self, service, dense_client, sparse_encoder
    ):
        """
        질의 임베딩(성공) - dense + sparse 결합

        입력 데이터
            - text = "질문", dense [0.1, 0.2, 0.3], sparse indices [5]

        예상 출력 데이터
            - dense [0.1, 0.2, 0.3], sparse indices [5]
        """
        dense_client.embed_query.return_value = [0.1, 0.2, 0.3]
        sparse_encoder.encode_query.return_value = SparseVector(
            indices=[5], values=[1.0]
        )

        result = asyncio.run(service.embed_query(MODEL, "질문"))

        assert result.dense == [0.1, 0.2, 0.3]
        assert result.sparse.indices == [5]

    def test_embed_query_success_with_sparse_disabled(
        self, service, dense_client, sparse_encoder
    ):
        """
        질의 임베딩(성공) - with_sparse=False

        입력 데이터
            - text = "질문", with_sparse = False

        예상 출력 데이터
            - dense만 채워지고 sparse None, sparse 인코더 미호출
        """
        dense_client.embed_query.return_value = [0.1, 0.2, 0.3]

        result = asyncio.run(service.embed_query(MODEL, "질문", with_sparse=False))

        assert result.dense == [0.1, 0.2, 0.3]
        assert result.sparse is None
        sparse_encoder.encode_query.assert_not_awaited()

    def test_embed_query_failed_with_unknown_model(self, service, dense_client):
        """
        질의 임베딩(실패) - 미등록 임베딩 모델

        입력 데이터
            - model_name = "unknown-model"

        예상 출력 데이터
            - raise UnsupportedEmbeddingModelError, dense client 미호출
        """
        with pytest.raises(UnsupportedEmbeddingModelError):
            asyncio.run(service.embed_query("unknown-model", "질문"))

        dense_client.embed_query.assert_not_awaited()
