from unittest.mock import AsyncMock

import pytest


@pytest.fixture
def qdrant_repository() -> AsyncMock:
    """Qdrant 저장소 대역."""
    return AsyncMock()


@pytest.fixture
def collection_meta_repository() -> AsyncMock:
    """컬렉션 메타 저장소 대역."""
    return AsyncMock()


@pytest.fixture
def status_repository() -> AsyncMock:
    """문서 진행 상태 저장소 대역."""
    return AsyncMock()


@pytest.fixture
def log_repository() -> AsyncMock:
    """이력 로그 저장소 대역."""
    return AsyncMock()


@pytest.fixture
def kafka_producer() -> AsyncMock:
    """Kafka producer 대역."""
    return AsyncMock()


@pytest.fixture
def embedding_service() -> AsyncMock:
    """임베딩 서비스 대역."""
    return AsyncMock()
