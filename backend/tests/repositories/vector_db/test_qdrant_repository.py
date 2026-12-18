import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from qdrant_client import models

from exceptions.vector_db import (
    CollectionAlreadyExistsError,
    CollectionNotFoundError,
)
from repositories.vector_db import QdrantRepository
from schemes.dto.embedding import SparseVector
from schemes.dto.qdrant import (
    CollectionDetail,
    CollectionSummary,
    DenseVectorDetail,
    SparseVectorDetail,
)
from schemes.dto.retrieval import RetrievedPoint
from schemes.requests import (
    CreateQdrantCollectionRequest,
    DenseVectorUpdateConfig,
    OptimizersConfigUpdate,
    SparseVectorUpdateConfig,
    UpdateQdrantCollectionRequest,
)


def _create_request(
    sparse_vectors: dict | None = None,
) -> CreateQdrantCollectionRequest:
    """dense 1개(+선택 sparse) collection 생성 요청 생성."""
    return CreateQdrantCollectionRequest(
        collection_name="docs",
        dense_vectors={"dense": {"size": 1024, "distance": "Cosine", "on_disk": False}},
        sparse_vectors=sparse_vectors or {},
        embedding_model={"name": "BAAI/bge-m3", "dimension": 1024, "normalize": True},
        on_disk_payload=True,
    )


def _dense_on_disk_request() -> UpdateQdrantCollectionRequest:
    """dense vector on_disk만 바꾸는 수정 요청 생성."""
    return UpdateQdrantCollectionRequest(
        dense_vectors={"dense": DenseVectorUpdateConfig(on_disk=True)}
    )


def _collection_info(optimizer: SimpleNamespace | None, **overrides) -> SimpleNamespace:
    """client.get_collection 응답 대역 생성(dense 1개, sparse 없음 기본)."""
    params = {
        "vectors": {
            "dense": models.VectorParams(
                size=1024, distance=models.Distance.COSINE, on_disk=True
            )
        },
        "sparse_vectors": None,
    }
    params.update(overrides.pop("params", {}))
    fields = {"status": models.CollectionStatus.GREEN, "points_count": 42}
    fields.update(overrides)
    return SimpleNamespace(
        **fields,
        config=SimpleNamespace(
            params=SimpleNamespace(**params), optimizer_config=optimizer
        ),
    )


@pytest.fixture
def client() -> AsyncMock:
    """Qdrant 비동기 client 대역(기본: 조회한 collection이 존재)."""
    fake = AsyncMock()
    fake.collection_exists.return_value = True
    return fake


@pytest.fixture
def repo(client: AsyncMock) -> QdrantRepository:
    """client 대역을 감싼 Qdrant 저장소."""
    return QdrantRepository(qdrant_client=SimpleNamespace(client=client))


class TestGetCollections:
    @pytest.mark.parametrize(
        "names", [["docs", "faq"], []], ids=["named_collections", "no_collections"]
    )
    def test_get_collections_success_with_listed_names(self, repo, client, names):
        """
        collection 목록 조회(성공) - client 응답을 CollectionSummary 목록으로 변환

        입력 데이터
            - client collections = [docs, faq] / []

        예상 출력 데이터
            - [CollectionSummary(docs), CollectionSummary(faq)] / []
        """
        client.get_collections.return_value = SimpleNamespace(
            collections=[SimpleNamespace(name=name) for name in names]
        )

        result = asyncio.run(repo.get_collections())

        assert result == [CollectionSummary(name=name) for name in names]

    def test_get_collections_failed_with_client_error(self, repo, client):
        """
        collection 목록 조회(실패) - Qdrant 연결 오류

        입력 데이터
            - client.get_collections가 ConnectionError

        예상 출력 데이터
            - ConnectionError 전파
        """
        client.get_collections.side_effect = ConnectionError("qdrant down")

        with pytest.raises(ConnectionError):
            asyncio.run(repo.get_collections())


class TestGetCollection:
    def test_get_collection_success_with_enum_normalization(self, repo, client):
        """
        collection 상세 조회(성공) - enum(status/distance/modifier)을 문자열로 정규화

        입력 데이터
            - status GREEN, dense(1024, COSINE, on_disk), sparse(IDF, on_disk)
            - optimizer(indexing_threshold 20000, default_segment_number 2)

        예상 출력 데이터
            - 같은 값의 CollectionDetail("green", "Cosine", "idf")
        """
        client.get_collection.return_value = _collection_info(
            SimpleNamespace(indexing_threshold=20000, default_segment_number=2),
            params={
                "sparse_vectors": {
                    "sparse": models.SparseVectorParams(
                        modifier=models.Modifier.IDF,
                        index=models.SparseIndexParams(on_disk=True),
                    )
                }
            },
        )

        result = asyncio.run(repo.get_collection("docs"))

        assert result == CollectionDetail(
            name="docs",
            status="green",
            points_count=42,
            dense_vectors={
                "dense": DenseVectorDetail(size=1024, distance="Cosine", on_disk=True)
            },
            sparse_vectors={"sparse": SparseVectorDetail(modifier="idf", on_disk=True)},
            indexing_threshold=20000,
            default_segment_number=2,
        )

    def test_get_collection_success_with_missing_optional_config(self, repo, client):
        """
        collection 상세 조회(성공) - 선택 설정이 없는 collection

        입력 데이터
            - points_count None, optimizer 없음
            - sparse vector 1개(modifier 없음, index 설정 없음)

        예상 출력 데이터
            - points_count 0, optimizer 값 None
            - sparse modifier None, on_disk False
        """
        client.get_collection.return_value = _collection_info(
            None,
            points_count=None,
            params={
                "sparse_vectors": {"sparse": SimpleNamespace(modifier=None, index=None)}
            },
        )

        result = asyncio.run(repo.get_collection("docs"))

        assert result.points_count == 0
        assert (result.indexing_threshold, result.default_segment_number) == (
            None,
            None,
        )
        assert result.sparse_vectors == {
            "sparse": SparseVectorDetail(modifier=None, on_disk=False)
        }

    def test_get_collection_failed_with_missing_collection(self, repo, client):
        """
        collection 상세 조회(실패) - 존재하지 않는 collection

        입력 데이터
            - collection_exists = False

        예상 출력 데이터
            - raise CollectionNotFoundError, 상세 조회 호출 없음
        """
        client.collection_exists.return_value = False

        with pytest.raises(CollectionNotFoundError):
            asyncio.run(repo.get_collection("missing"))

        client.get_collection.assert_not_awaited()


class TestCreateCollections:
    def test_create_collections_success_with_dense_only(self, repo, client):
        """
        collection 생성(성공) - dense vector만 구성

        입력 데이터
            - dense(1024, Cosine, on_disk False), sparse 없음, on_disk_payload True

        예상 출력 데이터
            - VectorParams로 변환해 전달, sparse_vectors_config None, 결과 True
        """
        client.collection_exists.return_value = False
        client.create_collection.return_value = True

        result = asyncio.run(repo.create_collections(_create_request()))

        assert result is True
        client.create_collection.assert_awaited_once_with(
            collection_name="docs",
            vectors_config={
                "dense": models.VectorParams(
                    size=1024, distance=models.Distance.COSINE, on_disk=False
                )
            },
            sparse_vectors_config=None,
            on_disk_payload=True,
        )

    def test_create_collections_success_with_sparse_vector(self, repo, client):
        """
        collection 생성(성공) - sparse vector 함께 구성

        입력 데이터
            - sparse = {"sparse": modifier idf, on_disk True}

        예상 출력 데이터
            - SparseVectorParams(IDF, on_disk True)로 변환해 전달
        """
        client.collection_exists.return_value = False

        asyncio.run(
            repo.create_collections(
                _create_request({"sparse": {"modifier": "idf", "on_disk": True}})
            )
        )

        kwargs = client.create_collection.call_args.kwargs
        assert kwargs["sparse_vectors_config"] == {
            "sparse": models.SparseVectorParams(
                modifier=models.Modifier.IDF,
                index=models.SparseIndexParams(on_disk=True),
            )
        }

    def test_create_collections_failed_with_duplicate_name(self, repo, client):
        """
        collection 생성(실패) - 이미 존재하는 이름

        입력 데이터
            - collection_exists = True

        예상 출력 데이터
            - raise CollectionAlreadyExistsError, 생성 호출 없음
        """
        with pytest.raises(CollectionAlreadyExistsError):
            asyncio.run(repo.create_collections(_create_request()))

        client.create_collection.assert_not_awaited()


class TestUpdateCollection:
    def test_update_collection_success_with_dense_on_disk(self, repo, client):
        """
        collection 수정(성공) - dense vector on_disk 변경

        입력 데이터
            - dense_vectors = {"dense": on_disk True}

        예상 출력 데이터
            - VectorParamsDiff(on_disk=True)로 변환해 전달, 결과 True
        """
        client.update_collection.return_value = True

        result = asyncio.run(repo.update_collection("docs", _dense_on_disk_request()))

        assert result is True
        kwargs = client.update_collection.call_args.kwargs
        assert kwargs["collection_name"] == "docs"
        assert kwargs["vectors_config"]["dense"] == models.VectorParamsDiff(
            on_disk=True
        )

    def test_update_collection_success_with_sparse_and_optimizer(self, repo, client):
        """
        collection 수정(성공) - sparse on_disk와 optimizer 설정 변경

        입력 데이터
            - sparse_vectors = {"sparse": on_disk False}
            - optimizers_config = indexing_threshold 1000

        예상 출력 데이터
            - SparseVectorParams(index on_disk False), OptimizersConfigDiff(1000) 전달
            - dense 설정은 전달하지 않음
        """
        request = UpdateQdrantCollectionRequest(
            sparse_vectors={"sparse": SparseVectorUpdateConfig(on_disk=False)},
            optimizers_config=OptimizersConfigUpdate(indexing_threshold=1000),
        )

        asyncio.run(repo.update_collection("docs", request))

        kwargs = client.update_collection.call_args.kwargs
        assert kwargs["sparse_vectors_config"] == {
            "sparse": models.SparseVectorParams(
                index=models.SparseIndexParams(on_disk=False)
            )
        }
        assert kwargs["optimizers_config"] == models.OptimizersConfigDiff(
            indexing_threshold=1000
        )
        assert "vectors_config" not in kwargs

    def test_update_collection_failed_with_missing_collection(self, repo, client):
        """
        collection 수정(실패) - 존재하지 않는 collection

        입력 데이터
            - collection_exists = False

        예상 출력 데이터
            - raise CollectionNotFoundError, 수정 호출 없음
        """
        client.collection_exists.return_value = False

        with pytest.raises(CollectionNotFoundError):
            asyncio.run(repo.update_collection("missing", _dense_on_disk_request()))

        client.update_collection.assert_not_awaited()


class TestDeleteCollection:
    @pytest.mark.parametrize("deleted", [True, False], ids=["deleted", "not_deleted"])
    def test_delete_collection_success_with_existing_collection(
        self, repo, client, deleted
    ):
        """
        collection 삭제(성공) - 존재하는 collection

        입력 데이터
            - collection_exists = True, client 삭제 결과 True / False

        예상 출력 데이터
            - client.delete_collection(collection_name="docs") 1회, 결과 그대로 반환
        """
        client.delete_collection.return_value = deleted

        result = asyncio.run(repo.delete_collection("docs"))

        assert result is deleted
        client.delete_collection.assert_awaited_once_with(collection_name="docs")

    def test_delete_collection_failed_with_missing_collection(self, repo, client):
        """
        collection 삭제(실패) - 존재하지 않는 collection

        입력 데이터
            - collection_exists = False

        예상 출력 데이터
            - raise CollectionNotFoundError, 삭제 호출 없음
        """
        client.collection_exists.return_value = False

        with pytest.raises(CollectionNotFoundError):
            asyncio.run(repo.delete_collection("missing"))

        client.delete_collection.assert_not_awaited()


class TestSearch:
    def test_search_success_with_hybrid_dense_and_sparse(self, repo, client):
        """
        하이브리드 검색(성공) - dense+sparse를 prefetch 후 RRF 병합

        입력 데이터
            - dense [0.1, 0.2], sparse(indices [1], values [1.0]), limit 5

        예상 출력 데이터
            - prefetch 2개(첫 번째 dense), FusionQuery(RRF), 결과 RetrievedPoint 1건
        """
        client.query_points.return_value = SimpleNamespace(
            points=[SimpleNamespace(id="chunk-1", score=0.9, payload={"text": "hello"})]
        )

        result = asyncio.run(
            repo.search(
                "docs",
                dense_vector_name="dense",
                dense=[0.1, 0.2],
                limit=5,
                sparse_vector_name="sparse",
                sparse=SparseVector(indices=[1], values=[1.0]),
            )
        )

        assert result == [
            RetrievedPoint(id="chunk-1", score=0.9, payload={"text": "hello"})
        ]
        kwargs = client.query_points.call_args.kwargs
        assert kwargs["collection_name"] == "docs"
        assert len(kwargs["prefetch"]) == 2
        assert kwargs["prefetch"][0] == models.Prefetch(
            query=[0.1, 0.2], using="dense", limit=5
        )
        assert kwargs["query"] == models.FusionQuery(fusion=models.Fusion.RRF)

    def test_search_success_with_dense_only_fallback(self, repo, client):
        """
        하이브리드 검색(성공) - sparse 인자 없으면 dense 단독 검색

        입력 데이터
            - dense [0.1, 0.2], sparse 없음

        예상 출력 데이터
            - query = dense, using = "dense", prefetch 없음, 결과 []
        """
        client.query_points.return_value = SimpleNamespace(points=[])

        result = asyncio.run(
            repo.search("docs", dense_vector_name="dense", dense=[0.1, 0.2], limit=5)
        )

        assert result == []
        kwargs = client.query_points.call_args.kwargs
        assert kwargs["query"] == [0.1, 0.2]
        assert kwargs["using"] == "dense"
        assert "prefetch" not in kwargs

    def test_search_failed_with_missing_collection(self, repo, client):
        """
        하이브리드 검색(실패) - 존재하지 않는 collection

        입력 데이터
            - collection_exists = False

        예상 출력 데이터
            - raise CollectionNotFoundError, 검색 호출 없음
        """
        client.collection_exists.return_value = False

        with pytest.raises(CollectionNotFoundError):
            asyncio.run(
                repo.search("missing", dense_vector_name="dense", dense=[0.1], limit=5)
            )

        client.query_points.assert_not_awaited()
