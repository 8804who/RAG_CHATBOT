import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.config import config
from exceptions.document import CollectionMetaNotFoundError
from exceptions.vector_db import CollectionNotFoundError
from schemes.dto.retrieval import RetrievedChunk
from schemes.responses import ChatUsageStat, EmbeddingUsageStat, UsageStatsResponse
from services.agent.tools import (
    build_arxiv_search_tool,
    build_calculator_tool,
    build_retrieval_tool,
    build_usage_stats_tool,
    build_web_search_tool,
)

_ARXIV_FEED = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/1234.5678v1</id>
    <title>A Great Paper</title>
    <summary>This paper studies a great topic in great depth.</summary>
    <published>2024-01-01T00:00:00Z</published>
    <author><name>Jane Doe</name></author>
  </entry>
</feed>
"""
_EMPTY_ARXIV_FEED = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<feed xmlns="http://www.w3.org/2005/Atom"></feed>'
)


def _chunk(chunk_id: str = "c1") -> RetrievedChunk:
    """검색된 청크 1건 생성."""
    return RetrievedChunk(
        chunk_id=chunk_id,
        document_id="d1",
        filename="a.txt",
        chunk_index=0,
        text="본문 내용입니다",
        score=0.9,
    )


def _arxiv_response(body: str) -> MagicMock:
    """urllib.request.urlopen 컨텍스트 매니저 응답 대역 생성."""
    response = MagicMock()
    response.read.return_value = body.encode("utf-8")
    response.__enter__.return_value = response
    return response


@pytest.fixture
def retrieval_service() -> AsyncMock:
    """청크 c1 1건을 돌려주는 검색 서비스 대역."""
    service = AsyncMock()
    service.retrieve.return_value = [_chunk()]
    return service


@pytest.fixture
def meta_repository() -> AsyncMock:
    """컬렉션 메타 저장소 대역."""
    return AsyncMock()


@pytest.fixture
def usage_stats_service() -> AsyncMock:
    """사용량 통계 서비스 대역."""
    return AsyncMock()


class TestBuildRetrievalTool:
    def test_build_retrieval_tool_success_with_pinned_collection(
        self, session_factory, retrieval_service, meta_repository
    ):
        """
        문서 검색 도구 생성(성공) - 컬렉션 고정 채팅

        입력 데이터
            - allowed_collection = "docs", query = "질문"

        예상 출력 데이터
            - query만 받는 도구, 결과 collection_name = "docs"
            - 도구 호출용 새 세션으로 검색, 카탈로그 조회 없음
        """
        tool = asyncio.run(
            build_retrieval_tool(
                session_factory, retrieval_service, meta_repository, "docs"
            )
        )

        result = asyncio.run(tool.ainvoke({"query": "질문"}))

        payload = json.loads(result)
        assert payload["results"][0]["chunk_id"] == "c1"
        assert payload["results"][0]["collection_name"] == "docs"
        retrieval_service.retrieve.assert_awaited_once_with(
            session_factory.sessions[0], "docs", "질문"
        )
        meta_repository.list_all.assert_not_awaited()

    def test_build_retrieval_tool_success_with_session_per_parallel_call(
        self, session_factory, retrieval_service, meta_repository
    ):
        """
        문서 검색 도구 생성(성공) - 병렬 도구 호출마다 독립 세션 사용

        입력 데이터
            - 같은 도구를 asyncio.gather로 동시에 2회 호출

        예상 출력 데이터
            - 호출마다 서로 다른 세션으로 검색, 호출 종료 후 열린 세션 0개
        """

        async def run() -> None:
            tool = await build_retrieval_tool(
                session_factory, retrieval_service, meta_repository, "docs"
            )
            await asyncio.gather(
                tool.ainvoke({"query": "a"}), tool.ainvoke({"query": "b"})
            )

        asyncio.run(run())

        used_sessions = [
            call.args[0] for call in retrieval_service.retrieve.await_args_list
        ]
        assert len(used_sessions) == 2
        assert used_sessions[0] is not used_sessions[1]
        assert session_factory.open_count == 0

    def test_build_retrieval_tool_success_with_routed_collection(
        self, session_factory, retrieval_service, meta_repository
    ):
        """
        문서 검색 도구 생성(성공) - 컬렉션 미지정(에이전트가 컬렉션 선택)

        입력 데이터
            - allowed_collection = None, 등록 컬렉션 docs("문서 모음")
            - 도구 호출 collection_name = "docs", query = "질문"

        예상 출력 데이터
            - 도구 설명에 컬렉션 이름·설명 포함, 결과 collection_name = "docs"
            - 카탈로그 조회 세션과 도구 호출 세션을 각각 따로 열고 닫음
        """
        meta_repository.list_all.return_value = [
            MagicMock(collection_name="docs", description="문서 모음")
        ]

        tool = asyncio.run(
            build_retrieval_tool(
                session_factory, retrieval_service, meta_repository, None
            )
        )
        result = asyncio.run(tool.ainvoke({"collection_name": "docs", "query": "질문"}))

        assert "docs" in tool.description
        assert "문서 모음" in tool.description
        assert json.loads(result)["results"][0]["collection_name"] == "docs"
        meta_repository.list_all.assert_awaited_once_with(session_factory.sessions[0])
        retrieval_service.retrieve.assert_awaited_once_with(
            session_factory.sessions[1], "docs", "질문"
        )
        assert session_factory.open_count == 0

    def test_build_retrieval_tool_success_with_no_registered_collections(
        self, session_factory, retrieval_service, meta_repository
    ):
        """
        문서 검색 도구 생성(성공) - 컬렉션 미지정인데 등록된 컬렉션이 없음

        입력 데이터
            - allowed_collection = None, list_all = []

        예상 출력 데이터
            - 도구 설명에 "(등록된 컬렉션이 없습니다)" 안내
        """
        meta_repository.list_all.return_value = []

        tool = asyncio.run(
            build_retrieval_tool(
                session_factory, retrieval_service, meta_repository, None
            )
        )

        assert "(등록된 컬렉션이 없습니다)" in tool.description

    def test_build_retrieval_tool_failed_with_retrieval_error(
        self, session_factory, retrieval_service, meta_repository
    ):
        """
        문서 검색 도구 생성(실패) - 검색 중 오류

        입력 데이터
            - allowed_collection = "docs", retrieve가 RuntimeError

        예상 출력 데이터
            - RuntimeError 전파, 도구 호출 세션은 닫힘(열린 세션 0개)
        """
        retrieval_service.retrieve.side_effect = RuntimeError("qdrant down")
        tool = asyncio.run(
            build_retrieval_tool(
                session_factory, retrieval_service, meta_repository, "docs"
            )
        )

        with pytest.raises(RuntimeError):
            asyncio.run(tool.ainvoke({"query": "질문"}))

        assert session_factory.open_count == 0

    def test_build_retrieval_tool_failed_with_unknown_routed_collection(
        self, session_factory, retrieval_service, meta_repository
    ):
        """
        문서 검색 도구 호출(실패) - 모델이 카탈로그에 없는 컬렉션 이름을 고름

        입력 데이터
            - 등록 컬렉션 docs, papers / 도구 호출 collection_name = "nope"

        예상 출력 데이터
            - 예외 대신 모델에 돌려줄 오류 문자열(잘못된 이름 + 가능한 이름 목록)
            - retrieve 호출 없음
        """
        meta_repository.list_all.return_value = [
            MagicMock(collection_name="docs", description=None),
            MagicMock(collection_name="papers", description=None),
        ]
        tool = asyncio.run(
            build_retrieval_tool(
                session_factory, retrieval_service, meta_repository, None
            )
        )

        result = asyncio.run(tool.ainvoke({"collection_name": "nope", "query": "질문"}))

        assert result == (
            "검색 실패: 'nope' 컬렉션이 없습니다. "
            "collection_name은 다음 중 하나여야 합니다: docs, papers"
        )
        retrieval_service.retrieve.assert_not_awaited()

    def test_build_retrieval_tool_failed_with_empty_catalog(
        self, session_factory, retrieval_service, meta_repository
    ):
        """
        문서 검색 도구 호출(실패) - 등록된 컬렉션이 하나도 없음(CI의 빈 DB)

        입력 데이터
            - list_all = [] / 도구 호출 collection_name = ""

        예상 출력 데이터
            - 검색할 컬렉션이 없다는 오류 문자열, retrieve 호출 없음
        """
        meta_repository.list_all.return_value = []
        tool = asyncio.run(
            build_retrieval_tool(
                session_factory, retrieval_service, meta_repository, None
            )
        )

        result = asyncio.run(tool.ainvoke({"collection_name": "", "query": "질문"}))

        assert result == (
            "검색 실패: '' 컬렉션이 없습니다. 검색할 수 있는 컬렉션이 없습니다"
        )
        retrieval_service.retrieve.assert_not_awaited()

    @pytest.mark.parametrize(
        "error",
        [
            CollectionMetaNotFoundError(message="meta 없음", code_path="test"),
            CollectionNotFoundError(message="qdrant 없음", code_path="test"),
        ],
    )
    def test_build_retrieval_tool_failed_with_collection_deleted_mid_chat(
        self, session_factory, retrieval_service, meta_repository, error
    ):
        """
        문서 검색 도구 호출(실패) - 도구 생성 후 호출 전에 컬렉션이 삭제됨

        입력 데이터
            - 등록 컬렉션 docs / 호출 시 retrieve가 컬렉션 없음 예외

        예상 출력 데이터
            - 예외 대신 컬렉션이 삭제됐다는 오류 문자열, 세션은 닫힘
        """
        meta_repository.list_all.return_value = [
            MagicMock(collection_name="docs", description=None)
        ]
        retrieval_service.retrieve.side_effect = error
        tool = asyncio.run(
            build_retrieval_tool(
                session_factory, retrieval_service, meta_repository, None
            )
        )

        result = asyncio.run(tool.ainvoke({"collection_name": "docs", "query": "질문"}))

        assert result == "검색 실패: 'docs' 컬렉션이 삭제되었습니다"
        assert session_factory.open_count == 0

    def test_build_retrieval_tool_failed_with_routed_unexpected_error(
        self, session_factory, retrieval_service, meta_repository
    ):
        """
        문서 검색 도구 호출(실패) - 컬렉션 없음 외의 검색 오류는 그대로 전파

        입력 데이터
            - 등록 컬렉션 docs / 호출 시 retrieve가 RuntimeError

        예상 출력 데이터
            - RuntimeError 전파
        """
        meta_repository.list_all.return_value = [
            MagicMock(collection_name="docs", description=None)
        ]
        retrieval_service.retrieve.side_effect = RuntimeError("qdrant down")
        tool = asyncio.run(
            build_retrieval_tool(
                session_factory, retrieval_service, meta_repository, None
            )
        )

        with pytest.raises(RuntimeError):
            asyncio.run(tool.ainvoke({"collection_name": "docs", "query": "질문"}))


class TestBuildCalculatorTool:
    @pytest.mark.parametrize(
        ("expression", "expected"),
        [("2 + 2 * 3", "8"), ("10 / 4", "2.5"), ("2 ** 10", "1024")],
    )
    def test_build_calculator_tool_success_with_valid_expression(
        self, expression, expected
    ):
        """
        계산기 도구(성공) - 산술 수식 계산

        입력 데이터
            - "2 + 2 * 3" / "10 / 4" / "2 ** 10"

        예상 출력 데이터
            - "8" / "2.5" / "1024"
        """
        tool = build_calculator_tool()

        assert tool.invoke({"expression": expression}) == expected

    @pytest.mark.parametrize(
        "expression",
        ["__import__('os')", "1 / 0", "unknown_name + 1"],
        ids=["dangerous_call", "division_by_zero", "undefined_name"],
    )
    def test_build_calculator_tool_failed_with_invalid_expression(self, expression):
        """
        계산기 도구(실패) - 계산 불가/위험한 입력

        입력 데이터
            - "__import__('os')" / "1 / 0" / "unknown_name + 1"

        예상 출력 데이터
            - 예외 대신 "계산 실패" 메시지 문자열(에이전트가 재시도 가능)
        """
        tool = build_calculator_tool()

        assert "계산 실패" in tool.invoke({"expression": expression})


class TestBuildUsageStatsTool:
    def test_build_usage_stats_tool_success_with_scoped_requester(
        self, session_factory, usage_stats_service
    ):
        """
        사용량 통계 도구(성공) - 호출자 본인 사용량만 조회(사용자 지정 인자 없음)

        입력 데이터
            - requester_id = 42, 사용 이력 없음

        예상 출력 데이터
            - get_user_stats(세션, 42) 호출, 세션 닫힘, total_cost = 0.0
        """
        usage_stats_service.get_user_stats.return_value = UsageStatsResponse(
            chat=[], embedding=[], total_cost=0.0, currency="USD"
        )
        tool = build_usage_stats_tool(
            session_factory, usage_stats_service, requester_id=42
        )

        result = asyncio.run(tool.ainvoke({}))

        usage_stats_service.get_user_stats.assert_awaited_once_with(
            session_factory.sessions[0], 42
        )
        assert session_factory.open_count == 0
        assert json.loads(result)["total_cost"] == 0.0

    def test_build_usage_stats_tool_success_with_usage_rows(
        self, session_factory, usage_stats_service
    ):
        """
        사용량 통계 도구(성공) - 채팅·임베딩 사용 행을 JSON으로 직렬화

        입력 데이터
            - 채팅 행 1건(gpt-4o-mini, 입력 10/출력 5/추론 1, 비용 0.5)
            - 임베딩 행 1건(bge-m3, 100 토큰, 단가 없음)

        예상 출력 데이터
            - chat/embedding 행 필드 그대로, total_cost = 0.5
        """
        usage_stats_service.get_user_stats.return_value = UsageStatsResponse(
            chat=[
                ChatUsageStat(
                    model="gpt-4o-mini",
                    input_tokens=10,
                    output_tokens=5,
                    reasoning_tokens=1,
                    total_tokens=16,
                    message_count=1,
                    cost=0.5,
                    currency="USD",
                )
            ],
            embedding=[
                EmbeddingUsageStat(
                    model="BAAI/bge-m3",
                    total_tokens=100,
                    document_count=1,
                    cost=None,
                    currency=None,
                )
            ],
            total_cost=0.5,
            currency="USD",
        )
        tool = build_usage_stats_tool(session_factory, usage_stats_service, 1)

        payload = json.loads(asyncio.run(tool.ainvoke({})))

        assert payload["chat"] == [
            {
                "model": "gpt-4o-mini",
                "input_tokens": 10,
                "output_tokens": 5,
                "reasoning_tokens": 1,
                "total_tokens": 16,
                "cost": 0.5,
                "currency": "USD",
            }
        ]
        assert payload["embedding"] == [
            {
                "model": "BAAI/bge-m3",
                "total_tokens": 100,
                "cost": None,
                "currency": None,
            }
        ]
        assert payload["total_cost"] == 0.5

    def test_build_usage_stats_tool_failed_with_service_error(
        self, session_factory, usage_stats_service
    ):
        """
        사용량 통계 도구(실패) - 통계 조회 오류

        입력 데이터
            - get_user_stats가 RuntimeError

        예상 출력 데이터
            - RuntimeError 전파, 세션 닫힘(열린 세션 0개)
        """
        usage_stats_service.get_user_stats.side_effect = RuntimeError("db down")
        tool = build_usage_stats_tool(session_factory, usage_stats_service, 1)

        with pytest.raises(RuntimeError):
            asyncio.run(tool.ainvoke({}))

        assert session_factory.open_count == 0


class TestBuildArxivSearchTool:
    def test_build_arxiv_search_tool_success_with_matching_query(self):
        """
        arXiv 검색 도구(성공) - Atom XML을 제목/저자/초록/링크 JSON으로 변환

        입력 데이터
            - query = "great topic", 논문 1건 피드

        예상 출력 데이터
            - 요청 URL에 all:great topic 인코딩, 결과 제목·링크·저자
        """
        tool = build_arxiv_search_tool()

        with patch(
            "urllib.request.urlopen", return_value=_arxiv_response(_ARXIV_FEED)
        ) as urlopen:
            result = tool.invoke({"query": "great topic"})

        assert "all%3Agreat+topic" in urlopen.call_args[0][0]
        paper = json.loads(result)["results"][0]
        assert paper["title"] == "A Great Paper"
        assert paper["url"] == "http://arxiv.org/abs/1234.5678v1"
        assert paper["authors"] == ["Jane Doe"]

    def test_build_arxiv_search_tool_success_with_no_results(self):
        """
        arXiv 검색 도구(성공) - 검색 결과 없음

        입력 데이터
            - entry 없는 피드

        예상 출력 데이터
            - {"results": []}
        """
        tool = build_arxiv_search_tool()

        with patch(
            "urllib.request.urlopen", return_value=_arxiv_response(_EMPTY_ARXIV_FEED)
        ):
            result = tool.invoke({"query": "nothing"})

        assert json.loads(result) == {"results": []}

    @pytest.mark.parametrize(
        "urlopen_kwargs",
        [
            {"side_effect": OSError("boom")},
            {"return_value": _arxiv_response("not xml")},
        ],
        ids=["network_error", "malformed_xml"],
    )
    def test_build_arxiv_search_tool_failed_with_unreadable_response(
        self, urlopen_kwargs
    ):
        """
        arXiv 검색 도구(실패) - 네트워크 오류 / XML이 아닌 응답

        입력 데이터
            - urlopen이 OSError / 응답 본문 "not xml"

        예상 출력 데이터
            - 예외 대신 "arXiv 검색 실패" 메시지 문자열(에이전트가 재시도 가능)
        """
        tool = build_arxiv_search_tool()

        with patch("urllib.request.urlopen", **urlopen_kwargs):
            result = tool.invoke({"query": "anything"})

        assert "arXiv 검색 실패" in result


class TestBuildWebSearchTool:
    @pytest.mark.parametrize("api_key", [None, ""], ids=["unset", "empty"])
    def test_build_web_search_tool_success_with_missing_api_key(
        self, monkeypatch, api_key
    ):
        """
        웹 검색 도구 생성(성공) - TAVILY_API_KEY 미설정/빈 값이면 도구 생략

        입력 데이터
            - TAVILY_API_KEY = None / ""

        예상 출력 데이터
            - None
        """
        monkeypatch.setattr(config, "TAVILY_API_KEY", api_key)

        assert build_web_search_tool() is None

    def test_build_web_search_tool_success_with_api_key(self, monkeypatch):
        """
        웹 검색 도구 생성(성공) - TAVILY_API_KEY 설정

        입력 데이터
            - TAVILY_API_KEY = "dummy-key"

        예상 출력 데이터
            - tavily_search 도구
        """
        monkeypatch.setattr(config, "TAVILY_API_KEY", "dummy-key")
        monkeypatch.setenv("TAVILY_API_KEY", "dummy-key")

        tool = build_web_search_tool()

        assert tool is not None
        assert tool.name == "tavily_search"
