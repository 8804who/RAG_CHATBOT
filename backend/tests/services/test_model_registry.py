from unittest.mock import AsyncMock

import pytest
from langchain_core.language_models import BaseChatModel

from clients.embedding.embedding_client import EmbeddingClient
from exceptions.chat import UnsupportedChatModelError
from exceptions.embedding import UnsupportedEmbeddingModelError
from schemes.dto.chat import RegisteredChatModel
from schemes.dto.embedding import RegisteredEmbeddingModel
from services.model_registry import ChatModelRegistry, EmbeddingModelRegistry

_EMBEDDING_INFO = RegisteredEmbeddingModel(
    name="BAAI/bge-m3", provider="fastembed", dimension=1024
)
_CHAT_INFO = RegisteredChatModel(name="gpt-4o-mini", provider="openai")
_UNKNOWN_MODELS = pytest.mark.parametrize(
    "model_name", ["unknown-model", ""], ids=["unknown_name", "empty_name"]
)


@pytest.fixture
def embedding_client() -> AsyncMock:
    """dense 임베딩 client 대역."""
    return AsyncMock(spec=EmbeddingClient)


@pytest.fixture
def embedding_registry(embedding_client: AsyncMock) -> EmbeddingModelRegistry:
    """BAAI/bge-m3 1개가 등록된 임베딩 모델 레지스트리."""
    return EmbeddingModelRegistry(
        catalog={"BAAI/bge-m3": (_EMBEDDING_INFO, embedding_client)}
    )


@pytest.fixture
def chat_client() -> AsyncMock:
    """채팅 모델 대역."""
    return AsyncMock(spec=BaseChatModel)


@pytest.fixture
def chat_registry(chat_client: AsyncMock) -> ChatModelRegistry:
    """gpt-4o-mini 1개가 등록된 채팅 모델 레지스트리."""
    return ChatModelRegistry(catalog={"gpt-4o-mini": (_CHAT_INFO, chat_client)})


class TestEmbeddingModelRegistry:
    def test_list_models_success_with_registered_models(self, embedding_registry):
        """
        임베딩 모델 목록(성공) - 등록 모델 1개

        입력 데이터
            - 카탈로그 = {BAAI/bge-m3}

        예상 출력 데이터
            - 모델 메타 1건(name BAAI/bge-m3, dimension 1024)
        """
        models = embedding_registry.list_models()

        assert len(models) == 1
        assert models[0].name == "BAAI/bge-m3"
        assert models[0].dimension == 1024

    def test_list_models_success_with_catalog_order(self, embedding_client):
        """
        임베딩 모델 목록(성공) - 등록 모델 여러 개

        입력 데이터
            - 카탈로그 = {BAAI/bge-m3, text-embedding-3-small}

        예상 출력 데이터
            - 카탈로그 등록 순서대로 모델 이름 2개
        """
        small = RegisteredEmbeddingModel(
            name="text-embedding-3-small", provider="openai", dimension=1536
        )
        registry = EmbeddingModelRegistry(
            catalog={
                "BAAI/bge-m3": (_EMBEDDING_INFO, embedding_client),
                "text-embedding-3-small": (small, embedding_client),
            }
        )

        names = [model.name for model in registry.list_models()]

        assert names == ["BAAI/bge-m3", "text-embedding-3-small"]

    def test_list_models_success_with_empty_catalog(self):
        """
        임베딩 모델 목록(성공) - 등록 모델 없음

        입력 데이터
            - 카탈로그 = {}

        예상 출력 데이터
            - 빈 리스트
        """
        assert EmbeddingModelRegistry(catalog={}).list_models() == []

    def test_get_info_success_with_registered_model(self, embedding_registry):
        """
        임베딩 모델 메타 조회(성공) - 등록 모델

        입력 데이터
            - model_name = "BAAI/bge-m3"

        예상 출력 데이터
            - 등록된 모델 메타 그대로
        """
        assert embedding_registry.get_info("BAAI/bge-m3") is _EMBEDDING_INFO

    @_UNKNOWN_MODELS
    def test_get_info_failed_with_unknown_model(self, embedding_registry, model_name):
        """
        임베딩 모델 메타 조회(실패) - 미등록 모델

        입력 데이터
            - model_name = "unknown-model" / ""

        예상 출력 데이터
            - raise UnsupportedEmbeddingModelError
        """
        with pytest.raises(UnsupportedEmbeddingModelError):
            embedding_registry.get_info(model_name)

    def test_resolve_success_with_registered_model(
        self, embedding_registry, embedding_client
    ):
        """
        임베딩 client resolve(성공) - 등록 모델

        입력 데이터
            - model_name = "BAAI/bge-m3"

        예상 출력 데이터
            - 등록된 client 그대로
        """
        assert embedding_registry.resolve("BAAI/bge-m3") is embedding_client

    @_UNKNOWN_MODELS
    def test_resolve_failed_with_unknown_model(self, embedding_registry, model_name):
        """
        임베딩 client resolve(실패) - 미등록 모델

        입력 데이터
            - model_name = "unknown-model" / ""

        예상 출력 데이터
            - raise UnsupportedEmbeddingModelError
        """
        with pytest.raises(UnsupportedEmbeddingModelError):
            embedding_registry.resolve(model_name)


class TestChatModelRegistry:
    def test_list_models_success_with_registered_models(self, chat_registry):
        """
        채팅 모델 목록(성공) - 등록 모델 1개

        입력 데이터
            - 카탈로그 = {gpt-4o-mini}

        예상 출력 데이터
            - 모델 메타 1건(name gpt-4o-mini, provider openai)
        """
        models = chat_registry.list_models()

        assert len(models) == 1
        assert models[0].name == "gpt-4o-mini"
        assert models[0].provider == "openai"

    def test_list_models_success_with_catalog_order(self, chat_client):
        """
        채팅 모델 목록(성공) - 등록 모델 여러 개

        입력 데이터
            - 카탈로그 = {gpt-4o-mini, gpt-4o}

        예상 출력 데이터
            - 카탈로그 등록 순서대로 모델 이름 2개
        """
        gpt_4o = RegisteredChatModel(name="gpt-4o", provider="openai")
        registry = ChatModelRegistry(
            catalog={
                "gpt-4o-mini": (_CHAT_INFO, chat_client),
                "gpt-4o": (gpt_4o, chat_client),
            }
        )

        names = [model.name for model in registry.list_models()]

        assert names == ["gpt-4o-mini", "gpt-4o"]

    def test_list_models_success_with_empty_catalog(self):
        """
        채팅 모델 목록(성공) - 등록 모델 없음

        입력 데이터
            - 카탈로그 = {}

        예상 출력 데이터
            - 빈 리스트
        """
        assert ChatModelRegistry(catalog={}).list_models() == []

    def test_get_info_success_with_registered_model(self, chat_registry):
        """
        채팅 모델 메타 조회(성공) - 등록 모델

        입력 데이터
            - model_name = "gpt-4o-mini"

        예상 출력 데이터
            - 등록된 모델 메타 그대로
        """
        assert chat_registry.get_info("gpt-4o-mini") is _CHAT_INFO

    @_UNKNOWN_MODELS
    def test_get_info_failed_with_unknown_model(self, chat_registry, model_name):
        """
        채팅 모델 메타 조회(실패) - 미등록 모델

        입력 데이터
            - model_name = "unknown-model" / ""

        예상 출력 데이터
            - raise UnsupportedChatModelError
        """
        with pytest.raises(UnsupportedChatModelError):
            chat_registry.get_info(model_name)

    def test_resolve_success_with_registered_model(self, chat_registry, chat_client):
        """
        채팅 모델 resolve(성공) - 등록 모델

        입력 데이터
            - model_name = "gpt-4o-mini"

        예상 출력 데이터
            - 등록된 채팅 모델 그대로
        """
        assert chat_registry.resolve("gpt-4o-mini") is chat_client

    @_UNKNOWN_MODELS
    def test_resolve_failed_with_unknown_model(self, chat_registry, model_name):
        """
        채팅 모델 resolve(실패) - 미등록 모델

        입력 데이터
            - model_name = "unknown-model" / ""

        예상 출력 데이터
            - raise UnsupportedChatModelError
        """
        with pytest.raises(UnsupportedChatModelError):
            chat_registry.resolve(model_name)
