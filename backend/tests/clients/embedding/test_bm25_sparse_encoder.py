import asyncio
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from clients.embedding.bm25_sparse_encoder import BM25SparseEncoder
from schemes.dto.embedding import SparseVector

SPARSE_TEXT_EMBEDDING = "clients.embedding.bm25_sparse_encoder.SparseTextEmbedding"


def _fake_model() -> MagicMock:
    """
    fastembed SparseTextEmbedding 대역 생성

    Returns:
        MagicMock: embed/query_embed가 고정 sparse 벡터를 돌려주는 모델
    """
    embedding = SimpleNamespace(indices=np.array([1, 7]), values=np.array([0.5, 1.5]))
    model = MagicMock()
    model.embed.side_effect = lambda texts: [embedding for _ in texts]
    model.query_embed.side_effect = lambda texts: [embedding]
    return model


EXPECTED = SparseVector(indices=[1, 7], values=[0.5, 1.5])


def test_init_success_with_model_not_loaded():
    """
    BM25 인코더 생성(성공) - 생성 시점에는 모델을 내려받거나 로드하지 않음

    입력 데이터
        - BM25SparseEncoder() 생성만 수행

    예상 출력 데이터
        - SparseTextEmbedding 생성 0회
    """
    with patch(SPARSE_TEXT_EMBEDDING) as sparse_cls:
        BM25SparseEncoder()

    sparse_cls.assert_not_called()


def test_encode_query_success_with_model_loaded_once_on_first_call():
    """
    쿼리 sparse 인코딩(성공) - 첫 호출에서 모델을 1회 로드하고 이후 재사용

    입력 데이터
        - encode_query("q") 1회, encode_documents(["a", "b"]) 1회 순차 호출

    예상 출력 데이터
        - SparseTextEmbedding(model_name="Qdrant/bm25") 생성 1회
        - 쿼리 결과 EXPECTED, 문서 결과 EXPECTED 2개
    """
    encoder = BM25SparseEncoder()

    async def run() -> tuple[SparseVector, list[SparseVector]]:
        return await encoder.encode_query("q"), await encoder.encode_documents(
            ["a", "b"]
        )

    with patch(SPARSE_TEXT_EMBEDDING, return_value=_fake_model()) as sparse_cls:
        query_vector, documents = asyncio.run(run())

    sparse_cls.assert_called_once_with(model_name="Qdrant/bm25")
    assert query_vector == EXPECTED
    assert documents == [EXPECTED, EXPECTED]


def test_encode_documents_success_with_concurrent_first_calls_loading_once():
    """
    문서 sparse 인코딩(성공) - 동시에 들어온 첫 호출들도 모델은 1회만 로드

    입력 데이터
        - 로드에 50ms 걸리는 모델로 encode_documents 8건을 asyncio.gather로 동시 호출

    예상 출력 데이터
        - SparseTextEmbedding 생성 1회, 8건 모두 [EXPECTED] 반환
    """
    encoder = BM25SparseEncoder()

    def slow_load(model_name: str) -> MagicMock:
        time.sleep(0.05)
        return _fake_model()

    async def run() -> list[list[SparseVector]]:
        return await asyncio.gather(
            *(encoder.encode_documents(["a"]) for _ in range(8))
        )

    with patch(SPARSE_TEXT_EMBEDDING, side_effect=slow_load) as sparse_cls:
        results = asyncio.run(run())

    assert sparse_cls.call_count == 1
    assert results == [[EXPECTED]] * 8


def test_encode_query_failed_with_model_load_error():
    """
    쿼리 sparse 인코딩(실패) - 모델 로드 실패는 그대로 전파되고 다음 호출에서 재시도

    입력 데이터
        - 첫 SparseTextEmbedding 생성이 OSError("download failed"), 두 번째는 정상

    예상 출력 데이터
        - 첫 encode_query는 OSError, 두 번째 encode_query는 EXPECTED
    """
    encoder = BM25SparseEncoder()

    with patch(
        SPARSE_TEXT_EMBEDDING, side_effect=[OSError("download failed"), _fake_model()]
    ) as sparse_cls:
        with pytest.raises(OSError, match="download failed"):
            asyncio.run(encoder.encode_query("q"))
        vector = asyncio.run(encoder.encode_query("q"))

    assert sparse_cls.call_count == 2
    assert vector == EXPECTED
