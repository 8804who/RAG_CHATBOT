import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

import main
from main import app


@pytest.fixture
def lifespan_mocks() -> dict:
    """
    lifespan이 여는 외부 자원(Qdrant·Redis·Kafka·체크포인터) 대역 생성

    Returns:
        dict: 자원 이름 → 대역
    """
    checkpointer = MagicMock()
    checkpointer.conn.open = AsyncMock()
    checkpointer.conn.close = AsyncMock()
    checkpointer.setup = AsyncMock()
    return {
        "qdrant": AsyncMock(),
        "redis": AsyncMock(),
        "kafka": AsyncMock(),
        "checkpointer": checkpointer,
    }


def _run_lifespan(mocks: dict) -> None:
    """
    외부 자원을 대역으로 바꾼 채 앱 lifespan 기동·종료 실행

    Parameters:
        mocks(dict): lifespan_mocks 픽스처 값
    """

    @asynccontextmanager
    async def fake_session():
        yield AsyncMock()

    async def run() -> None:
        async with main.lifespan(app):
            pass

    with (
        patch.object(main, "AsyncSessionLocal", fake_session),
        patch.object(main, "get_pricing_repository", return_value=AsyncMock()),
        patch.object(main, "get_qdrant_client", return_value=mocks["qdrant"]),
        patch.object(main, "get_redis_client", return_value=mocks["redis"]),
        patch.object(main, "get_kafka_producer", return_value=mocks["kafka"]),
        patch.object(main, "get_checkpointer", return_value=mocks["checkpointer"]),
        patch.object(main, "get_embedding_registry", MagicMock()),
        patch.object(main, "get_chat_model_registry", MagicMock()),
        patch.object(main, "get_sparse_encoder", MagicMock()),
        patch.object(main, "get_langfuse_handler", MagicMock()),
        patch.object(main, "ensure_topics", AsyncMock()),
    ):
        asyncio.run(run())


def test_metrics_success_with_prior_request():
    """
    Prometheus 메트릭 노출(성공)

    입력 데이터
        - GET /health 1회 호출 후 GET /metrics

    예상 출력 데이터
        - 200 응답, http_request 계열 메트릭과 /health 라우트 템플릿 라벨 포함
        - /metrics 자체는 계측 대상에서 제외
    """
    # lifespan(Postgres/Kafka 연결)을 띄우지 않도록 컨텍스트 매니저 없이 사용한다.
    client = TestClient(app)
    client.get("/health")

    response = client.get("/metrics")

    assert response.status_code == 200
    assert "http_requests_total" in response.text
    assert "http_request_duration_seconds" in response.text
    assert 'handler="/health"' in response.text
    assert 'handler="/metrics"' not in response.text


def test_lifespan_success_with_all_resources_closed(lifespan_mocks):
    """
    앱 lifespan(성공) - 정상 기동·종료 시 모든 자원 정리

    입력 데이터
        - 모든 외부 자원 정상

    예상 출력 데이터
        - 체크포인터 풀·Qdrant·Redis·Kafka 모두 close 1회
    """
    _run_lifespan(lifespan_mocks)

    lifespan_mocks["checkpointer"].conn.close.assert_awaited_once()
    lifespan_mocks["qdrant"].close.assert_awaited_once()
    lifespan_mocks["redis"].close.assert_awaited_once()
    lifespan_mocks["kafka"].close.assert_awaited_once()


def test_lifespan_failed_with_checkpointer_setup_error(lifespan_mocks):
    """
    앱 lifespan(실패) - Kafka 시작 이후 체크포인터 setup 실패(CR-014 F6)

    입력 데이터
        - checkpointer.setup()이 RuntimeError

    예상 출력 데이터
        - RuntimeError 전파, 이미 연 풀·Qdrant·Redis·Kafka는 모두 close
    """
    lifespan_mocks["checkpointer"].setup.side_effect = RuntimeError("db down")

    with pytest.raises(RuntimeError):
        _run_lifespan(lifespan_mocks)

    lifespan_mocks["checkpointer"].conn.close.assert_awaited_once()
    lifespan_mocks["qdrant"].close.assert_awaited_once()
    lifespan_mocks["redis"].close.assert_awaited_once()
    lifespan_mocks["kafka"].close.assert_awaited_once()


def test_lifespan_failed_with_one_close_error(lifespan_mocks):
    """
    앱 lifespan(실패) - 종료 중 한 자원 close 실패해도 나머지는 정리

    입력 데이터
        - checkpointer 풀 close가 RuntimeError

    예상 출력 데이터
        - RuntimeError 전파, Qdrant·Redis·Kafka는 close
    """
    lifespan_mocks["checkpointer"].conn.close.side_effect = RuntimeError("close failed")

    with pytest.raises(RuntimeError):
        _run_lifespan(lifespan_mocks)

    lifespan_mocks["qdrant"].close.assert_awaited_once()
    lifespan_mocks["redis"].close.assert_awaited_once()
    lifespan_mocks["kafka"].close.assert_awaited_once()


def _login_set_cookie() -> str:
    """구글 메타데이터 조회만 대역으로 바꾸고 로그인 시작 → oauth_state Set-Cookie 헤더 반환."""
    from unittest.mock import AsyncMock, patch

    from core.oauth import oauth

    metadata = {
        "authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth"
    }
    with patch.object(
        oauth.google, "load_server_metadata", AsyncMock(return_value=metadata)
    ):
        response = TestClient(app).get(
            "/api/v1/auth/google/login", follow_redirects=False
        )
    assert response.status_code == 302
    return response.headers["set-cookie"]


def test_google_oauth_login_success_with_short_lived_state_cookie():
    """
    OAuth state 쿠키 수명(성공) - 로그인 시작 시 10분짜리 oauth_state 쿠키

    입력 데이터
        - GET /api/v1/auth/google/login (구글 메타데이터 조회만 대역)

    예상 출력 데이터
        - 302, Set-Cookie: oauth_state=...; Max-Age=600 (기본 14일 아님)
    """
    set_cookie = _login_set_cookie()

    assert set_cookie.startswith("oauth_state=")
    assert "Max-Age=600" in set_cookie
    assert "httponly" in set_cookie.lower()


def test_api_docs_success_with_default_enabled():
    """
    API 문서 노출(성공) - 기본 설정(API_DOCS_ENABLED=True)

    입력 데이터
        - GET /docs, /redoc, /openapi.json

    예상 출력 데이터
        - 모두 200(개발 기본 동작 유지)
    """
    client = TestClient(app)

    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 200


def test_api_docs_failed_with_docs_disabled():
    """
    API 문서 노출(실패) - API_DOCS_ENABLED=false로 기동

    입력 데이터
        - 환경변수 API_DOCS_ENABLED=false로 앱을 새 프로세스에서 임포트
        - GET /docs, /redoc, /openapi.json

    예상 출력 데이터
        - 모두 404, /health는 200 그대로
    """
    import os
    import subprocess
    import sys
    from pathlib import Path

    # 앱 인스턴스는 임포트 시점에 설정을 읽으므로 별도 프로세스에서 확인한다.
    script = (
        "from fastapi.testclient import TestClient\n"
        "from main import app\n"
        "c = TestClient(app)\n"
        "print([c.get(p).status_code for p in "
        "('/docs', '/redoc', '/openapi.json', '/health')])\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[1] / "app",
        env={**os.environ, "API_DOCS_ENABLED": "false"},
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip().splitlines()[-1] == "[404, 404, 404, 200]"
