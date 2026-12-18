import asyncio
from unittest.mock import AsyncMock

import pytest

from schemes.dto.usage import ChatUsageRow, EmbeddingUsageRow, ModelPrice
from services.usage.usage_stats_service import UsageStatsService


@pytest.fixture
def log_repo() -> AsyncMock:
    """사용량 집계 로그 저장소 대역."""
    return AsyncMock()


@pytest.fixture
def pricing_repo() -> AsyncMock:
    """모델 단가 저장소 대역."""
    return AsyncMock()


@pytest.fixture
def service(log_repo: AsyncMock, pricing_repo: AsyncMock) -> UsageStatsService:
    """대역 의존성으로 만든 사용량 통계 서비스."""
    return UsageStatsService(log_repository=log_repo, pricing_repository=pricing_repo)


def test_get_user_stats_success_with_pricing(service, log_repo, pricing_repo):
    """
    사용자 사용량 통계(성공) - 모델별 단가로 비용 계산 후 합산

    입력 데이터
        - 임베딩 text-embedding-3-small 1M 토큰(단가 0.02/1M)
        - 채팅 claude 입력 1M, 출력 0.5M, 추론 0.5M(단가 입력 3.0/1M, 출력 15.0/1M)

    예상 출력 데이터
        - 임베딩 비용 0.02, 채팅 total_tokens 2M·비용 18.0, total_cost 18.02
    """
    log_repo.aggregate_embedding_usage.return_value = [
        EmbeddingUsageRow(
            model="text-embedding-3-small", total_tokens=1_000_000, document_count=2
        ),
    ]
    log_repo.aggregate_chat_usage.return_value = [
        ChatUsageRow(
            model="claude",
            input_tokens=1_000_000,
            output_tokens=500_000,
            reasoning_tokens=500_000,
            message_count=3,
        ),
    ]
    pricing_repo.get_price_map.return_value = {
        "text-embedding-3-small": ModelPrice(
            input_price_per_1m=0.02, output_price_per_1m=0.0, currency="USD"
        ),
        # 입력 3.0/1M, 출력 15.0/1M
        "claude": ModelPrice(
            input_price_per_1m=3.0, output_price_per_1m=15.0, currency="USD"
        ),
    }

    result = asyncio.run(service.get_user_stats(AsyncMock(), requester_id=1))

    # 임베딩: 1M 토큰 * 0.02 = 0.02
    assert result.embedding[0].cost == 0.02
    # 채팅: 입력 1M*3.0=3.0 + (출력 0.5M + 추론 0.5M)*15.0 = 15.0 → 18.0
    assert result.chat[0].total_tokens == 2_000_000
    assert result.chat[0].cost == 18.0
    # 전체 비용 = 0.02 + 18.0
    assert result.total_cost == 18.02


def test_get_user_stats_success_with_unpriced_model(service, log_repo, pricing_repo):
    """
    사용자 사용량 통계(성공) - 단가가 없는 모델

    입력 데이터
        - 임베딩 unpriced 1M 토큰, 단가표 비어 있음

    예상 출력 데이터
        - cost None, currency None, total_cost 0.0(합산 제외)
    """
    log_repo.aggregate_embedding_usage.return_value = [
        EmbeddingUsageRow(model="unpriced", total_tokens=1_000_000, document_count=1),
    ]
    log_repo.aggregate_chat_usage.return_value = []
    pricing_repo.get_price_map.return_value = {}

    result = asyncio.run(service.get_user_stats(AsyncMock(), requester_id=1))

    assert result.embedding[0].cost is None
    assert result.embedding[0].currency is None
    assert result.total_cost == 0.0


def test_get_user_stats_success_with_empty_usage(service, log_repo, pricing_repo):
    """
    사용자 사용량 통계(성공) - 사용 이력 없음

    입력 데이터
        - 임베딩·채팅 집계 행 없음

    예상 출력 데이터
        - 빈 목록, total_cost 0.0
    """
    log_repo.aggregate_embedding_usage.return_value = []
    log_repo.aggregate_chat_usage.return_value = []
    pricing_repo.get_price_map.return_value = {}

    result = asyncio.run(service.get_user_stats(AsyncMock(), requester_id=1))

    assert result.embedding == []
    assert result.chat == []
    assert result.total_cost == 0.0
