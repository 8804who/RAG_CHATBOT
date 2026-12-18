import logging

import pytest

from core.config import config
from core.logging_config import (
    _ApiCallIdLogFilter,
    _InfraEndpointAccessLogFilter,
    configure_logging,
)
from core.request_context import api_call_id_var


def _record() -> logging.LogRecord:
    """일반 INFO 로그 레코드 생성."""
    return logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="hello",
        args=(),
        exc_info=None,
    )


def _access_record(path: str) -> logging.LogRecord:
    """
    uvicorn.access 로그 레코드 생성

    args 형식: (client_addr, method, full_path, http_version, status)

    Parameters:
        path(str): 요청 경로(쿼리스트링 포함 가능)

    Returns:
        logging.LogRecord: access 로그 레코드
    """
    return logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='%s - "%s %s HTTP/%s" %d',
        args=("127.0.0.1:5000", "GET", path, "1.1", 200),
        exc_info=None,
    )


class TestApiCallIdLogFilter:
    @pytest.mark.parametrize(
        ("api_call_id", "expected"),
        [("abc123", "abc123"), (None, "-"), ("", "-")],
        ids=["api_call_id_set", "no_api_call_id", "empty_api_call_id"],
    )
    def test_filter_success_with_api_call_id_context(self, api_call_id, expected):
        """
        api_call_id 주입(성공) - 요청 컨텍스트 값 / 요청 컨텍스트 밖(워커, 시작 로그 등)

        입력 데이터
            - contextvar api_call_id = "abc123" / None / ""

        예상 출력 데이터
            - filter() True, record.api_call_id = "abc123" / "-" / "-"
        """
        token = api_call_id_var.set(api_call_id)
        try:
            record = _record()
            result = _ApiCallIdLogFilter().filter(record)
        finally:
            api_call_id_var.reset(token)

        assert result is True
        assert record.api_call_id == expected


class TestInfraEndpointAccessLogFilter:
    @pytest.mark.parametrize("path", ["/health", "/metrics", "/metrics?x=1"])
    def test_filter_failed_with_infra_path(self, monkeypatch, path):
        """
        인프라 경로 access 로그 차단(실패=드롭)

        입력 데이터
            - LOG_INFRA_ENDPOINTS = False, 경로 /health, /metrics(쿼리스트링 포함)

        예상 출력 데이터
            - filter()가 False를 반환해 로그가 출력되지 않음
        """
        monkeypatch.setattr(config, "LOG_INFRA_ENDPOINTS", False)

        assert _InfraEndpointAccessLogFilter().filter(_access_record(path)) is False

    def test_filter_success_with_api_path(self, monkeypatch):
        """
        일반 API 경로 access 로그 통과(성공)

        입력 데이터
            - LOG_INFRA_ENDPOINTS = False, 경로 /api/v1/models

        예상 출력 데이터
            - filter()가 True를 반환
        """
        monkeypatch.setattr(config, "LOG_INFRA_ENDPOINTS", False)

        assert _InfraEndpointAccessLogFilter().filter(_access_record("/api/v1/models"))

    def test_filter_success_with_logging_enabled(self, monkeypatch):
        """
        환경 변수로 인프라 경로 로그 노출(성공)

        입력 데이터
            - LOG_INFRA_ENDPOINTS = True, 경로 /health

        예상 출력 데이터
            - filter()가 True를 반환
        """
        monkeypatch.setattr(config, "LOG_INFRA_ENDPOINTS", True)

        assert _InfraEndpointAccessLogFilter().filter(_access_record("/health"))


class TestConfigureLogging:
    def test_configure_logging_success_with_repeated_calls(self):
        """
        전역 로깅 설정(성공) - 진입점에서 두 번 호출해도 핸들러 누적 없음

        입력 데이터
            - configure_logging() 2회 호출

        예상 출력 데이터
            - root logger 핸들러 1개, 그 핸들러에 api_call_id 상관관계 필터 등록
        """
        configure_logging()
        configure_logging()

        root = logging.getLogger()
        assert len(root.handlers) == 1
        assert any(
            isinstance(log_filter, _ApiCallIdLogFilter)
            for log_filter in root.handlers[0].filters
        )

    def test_configure_logging_success_with_access_filter_attached(self):
        """
        전역 로깅 설정(성공) - uvicorn access 로거 필터 등록

        입력 데이터
            - configure_logging() 2회 호출

        예상 출력 데이터
            - uvicorn.access 로거에 인프라 경로 필터가 정확히 1개 등록
        """
        configure_logging()
        configure_logging()

        access_filters = logging.getLogger("uvicorn.access").filters
        assert (
            sum(isinstance(f, _InfraEndpointAccessLogFilter) for f in access_filters)
            == 1
        )

    def test_configure_logging_success_with_configured_level(self, monkeypatch):
        """
        전역 로깅 설정(성공) - root logger 레벨을 설정값으로 지정

        입력 데이터
            - LOG_LEVEL = "DEBUG"

        예상 출력 데이터
            - root logger 레벨 DEBUG(기본 WARNING이면 INFO/DEBUG 로그 소실)
        """
        root = logging.getLogger()
        monkeypatch.setattr(root, "level", root.level)
        monkeypatch.setattr(config, "LOG_LEVEL", "DEBUG")

        configure_logging()

        assert root.level == logging.DEBUG
