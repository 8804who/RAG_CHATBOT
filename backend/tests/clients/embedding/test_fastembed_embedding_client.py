import asyncio
import time
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from clients.embedding.fastembed_embedding_client import FastEmbedEmbeddingClient

MODEL = "intfloat/multilingual-e5-large"
TEXT_EMBEDDING = "clients.embedding.fastembed_embedding_client.TextEmbedding"


def _fake_model() -> MagicMock:
    """
    fastembed TextEmbedding 대역 생성

    Returns:
        MagicMock: embed/query_embed가 고정 벡터를 돌려주는 모델
    """
    model = MagicMock()
    model.embed.side_effect = lambda texts: [np.array([0.1, 0.2]) for _ in texts]
    model.query_embed.side_effect = lambda texts: [np.array([0.3, 0.4])]
    return model


def test_init_success_with_model_not_loaded():
    """
    클라이언트 생성(성공) - 생성 시점에는 모델을 내려받거나 로드하지 않음

    입력 데이터
        - FastEmbedEmbeddingClient(MODEL, 1024) 생성만 수행

    예상 출력 데이터
        - TextEmbedding 생성 0회, model_name/dimension은 그대로 노출
    """
    with patch(TEXT_EMBEDDING) as text_embedding_cls:
        client = FastEmbedEmbeddingClient(model_name=MODEL, dimension=1024)

    text_embedding_cls.assert_not_called()
    assert client.model_name == MODEL
    assert client.dimension == 1024


def test_embed_query_success_with_model_loaded_once_on_first_call():
    """
    쿼리 임베딩(성공) - 첫 호출에서 모델을 1회 로드하고 이후 재사용

    입력 데이터
        - embed_query("q") 2회, embed_documents(["a", "b"]) 1회 순차 호출

    예상 출력 데이터
        - TextEmbedding(model_name=MODEL) 생성 1회
        - embed_query 결과 [0.3, 0.4], embed_documents 결과 벡터 2개, tokens=None
    """
    client = FastEmbedEmbeddingClient(model_name=MODEL, dimension=2)

    async def run() -> tuple[list[float], list[float]]:
        first = await client.embed_query("q")
        await client.embed_query("q")
        documents = await client.embed_documents(["a", "b"])
        return first, documents

    with patch(TEXT_EMBEDDING, return_value=_fake_model()) as text_embedding_cls:
        query_vector, documents = asyncio.run(run())

    text_embedding_cls.assert_called_once_with(model_name=MODEL)
    assert query_vector == [0.3, 0.4]
    assert documents.vectors == [[0.1, 0.2], [0.1, 0.2]]
    assert documents.tokens is None


def test_embed_documents_success_with_concurrent_first_calls_loading_once():
    """
    문서 임베딩(성공) - 동시에 들어온 첫 호출들도 모델은 1회만 로드

    입력 데이터
        - 로드에 50ms 걸리는 모델로 embed_documents 8건을 asyncio.gather로 동시 호출

    예상 출력 데이터
        - TextEmbedding 생성 1회, 8건 모두 벡터 1개씩 반환
    """
    client = FastEmbedEmbeddingClient(model_name=MODEL, dimension=2)

    def slow_load(model_name: str) -> MagicMock:
        time.sleep(0.05)
        return _fake_model()

    async def run() -> list:
        return await asyncio.gather(*(client.embed_documents(["a"]) for _ in range(8)))

    with patch(TEXT_EMBEDDING, side_effect=slow_load) as text_embedding_cls:
        results = asyncio.run(run())

    assert text_embedding_cls.call_count == 1
    assert all(result.vectors == [[0.1, 0.2]] for result in results)


def test_embed_query_failed_with_model_load_error():
    """
    쿼리 임베딩(실패) - 모델 로드 실패는 호출자에게 그대로 전파되고 다음 호출에서 재시도

    입력 데이터
        - 첫 TextEmbedding 생성이 OSError("download failed"), 두 번째는 정상

    예상 출력 데이터
        - 첫 embed_query는 OSError, 두 번째 embed_query는 [0.3, 0.4]
    """
    client = FastEmbedEmbeddingClient(model_name=MODEL, dimension=2)

    with patch(
        TEXT_EMBEDDING, side_effect=[OSError("download failed"), _fake_model()]
    ) as text_embedding_cls:
        with pytest.raises(OSError, match="download failed"):
            asyncio.run(client.embed_query("q"))
        vector = asyncio.run(client.embed_query("q"))

    assert text_embedding_cls.call_count == 2
    assert vector == [0.3, 0.4]
