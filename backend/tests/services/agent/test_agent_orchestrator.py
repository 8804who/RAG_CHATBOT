import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import anyio
import pytest
from langchain.agents.middleware import SummarizationMiddleware
from langchain_core.callbacks import UsageMetadataCallbackHandler
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    ToolMessage,
)
from langchain_core.outputs import ChatGenerationChunk
from langgraph.checkpoint.memory import InMemorySaver

from core.constants import (
    CHAT_SUMMARY_MODEL,
    CHAT_TURN_LOCK_TTL_SECONDS,
    CHAT_TURN_TIMEOUT_SECONDS,
)
from exceptions.chat import (
    ChatAccessDeniedError,
    ChatNotFoundError,
    ChatTurnInProgressError,
    UnsupportedChatModelError,
)
from exceptions.document import CollectionMetaNotFoundError
from models import Chat, ChatMessage, User
from schemes.dto.chat import ChatStreamEvent, ChatSummary, ChatTurnResult
from services.agent.agent_orchestrator import AgentChatOrchestrator, _extract_citations

_MODULE = "services.agent.agent_orchestrator"
_LOCK_KEY = "chat:turn-lock:c1"


# ---------------------------------------------------------------------------
# 빌더
# ---------------------------------------------------------------------------


def _chat(owner_id: int | None = 1, collection_name: str | None = "docs") -> Chat:
    """채팅 c1(gpt-4o-mini) 생성."""
    return Chat(
        id="c1",
        collection_name=collection_name,
        chat_model="gpt-4o-mini",
        owner_id=owner_id,
    )


def _summary(chat_id: str, title: str | None) -> ChatSummary:
    """저장소가 돌려주는 채팅 요약 행 생성."""
    return ChatSummary(
        id=chat_id,
        title=title,
        chat_model="gpt-4o-mini",
        collection_name=None,
        created_at=datetime(2026, 11, 26, 12, 0, tzinfo=UTC),
        last_message_at=None,
    )


def _usage(input_tokens: int, output_tokens: int, reasoning: int = 0) -> dict:
    """모델 1개의 usage_metadata 생성."""
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
        "output_token_details": {"reasoning": reasoning},
    }


def _tool_message(**kwargs: object) -> ToolMessage:
    """search_documents 도구 결과 메시지 생성(kwargs로 필드 덮어쓰기)."""
    fields = {"content": "{}", "name": "search_documents", "tool_call_id": "t1"}
    fields.update(kwargs)
    return ToolMessage(**fields)


def _results(*items: dict) -> str:
    """도구 결과 JSON({"results": [...]}) 생성."""
    return json.dumps({"results": list(items)})


def _search_tool_call(query: str = "q") -> dict:
    """모델이 내는 search_documents tool_call 생성."""
    return {
        "name": "search_documents",
        "args": {"query": query},
        "id": "call_1",
        "type": "tool_call",
    }


def _fill_usage(config: dict, usage: dict | None) -> None:
    """실행 콜백의 UsageMetadataCallbackHandler에 모델별 usage 기록."""
    for callback in config["callbacks"]:
        if isinstance(callback, UsageMetadataCallbackHandler):
            callback.usage_metadata = dict(usage or {})


def _fake_graph(
    messages: list, usage: dict | None = None, before: list | None = None
) -> MagicMock:
    """
    비스트리밍 그래프 대역 생성

    ainvoke는 messages를 최종 상태로 돌려주고 usage 콜백을 채운다.
    aget_state는 턴 시작 전 스레드 메시지(before)를 돌려준다.

    Parameters:
        messages(list): 실행 후 스레드 메시지
        usage(dict | None): 모델별 usage(요약 호출 포함)
        before(list | None): 턴 시작 전 스레드 메시지

    Returns:
        MagicMock: create_agent가 돌려줄 그래프
    """

    async def ainvoke(state: dict, config: dict, **kwargs: object) -> dict:
        _fill_usage(config, usage)
        return {"messages": messages}

    graph = MagicMock()
    graph.ainvoke = AsyncMock(side_effect=ainvoke)
    graph.aget_state = AsyncMock(
        return_value=SimpleNamespace(values={"messages": list(before or [])})
    )
    graph.aupdate_state = AsyncMock()
    return graph


def _fake_stream_graph(
    chunks: list,
    messages: list,
    before: list | None = None,
    usage: dict | None = None,
    error: BaseException | None = None,
) -> MagicMock:
    """
    스트리밍 그래프 대역 생성

    astream(stream_mode="messages")은 (chunk, metadata) 쌍을 차례로 내고, error가
    있으면 모든 chunk 뒤에 던진다. aget_state는 첫 호출에 턴 시작 전 메시지(before),
    이후 호출에 실행 후 스레드 메시지(messages)를 돌려준다.

    Parameters:
        chunks(list): (chunk, metadata) 목록
        messages(list): 실행 후 스레드 메시지
        before(list | None): 턴 시작 전 스레드 메시지
        usage(dict | None): 모델별 usage
        error(BaseException | None): 모든 chunk 뒤에 던질 예외

    Returns:
        MagicMock: create_agent가 돌려줄 그래프
    """

    async def astream(state: dict, config: dict, **kwargs: object):
        _fill_usage(config, usage)
        for chunk in chunks:
            yield chunk
        if error is not None:
            raise error

    graph = MagicMock()
    graph.astream = MagicMock(side_effect=astream)
    graph.aget_state = AsyncMock(
        side_effect=[
            SimpleNamespace(values={"messages": list(before or [])}),
            SimpleNamespace(values={"messages": messages}),
        ]
    )
    graph.aupdate_state = AsyncMock()
    return graph


def _model_chunk(text: str, node: str = "model") -> tuple:
    """astream(stream_mode="messages")의 (chunk, metadata) 쌍 생성."""
    return AIMessageChunk(content=text), {"langgraph_node": node}


class _ToolCallingFakeModel(GenericFakeChatModel):
    """bind_tools를 지원하는 스크립트형 가짜 채팅 모델(create_agent용)."""

    def bind_tools(self, tools: list, **kwargs: object) -> "_ToolCallingFakeModel":
        return self


class _ToolCallStreamingFakeModel(_ToolCallingFakeModel):
    """tool_calls까지 chunk 1개로 스트리밍하는 가짜 모델(GenericFakeChatModel은 본문만 스트리밍)."""

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        message = next(self.messages)
        tool_call_chunks = [
            {
                "name": call["name"],
                "args": json.dumps(call["args"]),
                "id": call["id"],
                "index": index,
            }
            for index, call in enumerate(message.tool_calls)
        ]
        yield ChatGenerationChunk(
            message=AIMessageChunk(
                content=message.content, tool_call_chunks=tool_call_chunks
            )
        )


# ---------------------------------------------------------------------------
# 실행 헬퍼
# ---------------------------------------------------------------------------


def _send(
    orchestrator: AgentChatOrchestrator,
    requester: User,
    db: AsyncMock | None = None,
    chat_id: str = "c1",
) -> ChatTurnResult:
    """send_message(query="질문") 동기 실행."""
    return asyncio.run(
        orchestrator.send_message(
            db or AsyncMock(), chat_id=chat_id, query="질문", requester=requester
        )
    )


async def _collect(events: AsyncIterator[ChatStreamEvent]) -> list[ChatStreamEvent]:
    """스트림 이벤트를 끝까지 소비해 목록으로 수집."""
    return [event async for event in events]


def _stream(
    orchestrator: AgentChatOrchestrator, requester: User
) -> list[ChatStreamEvent]:
    """stream_message(query="질문")를 끝까지 소비해 이벤트 목록 반환."""

    async def run() -> list[ChatStreamEvent]:
        events = await orchestrator.stream_message(
            AsyncMock(), chat_id="c1", query="질문", requester=requester
        )
        return await _collect(events)

    return asyncio.run(run())


def _open_stream(orchestrator: AgentChatOrchestrator, requester: User) -> None:
    """stream_message 호출만(스트림 시작 전 검증) 동기 실행."""
    asyncio.run(
        orchestrator.stream_message(
            AsyncMock(), chat_id="c1", query="질문", requester=requester
        )
    )


def _delete(orchestrator: AgentChatOrchestrator, requester: User) -> None:
    """delete_chat(chat_id="c1") 동기 실행."""
    asyncio.run(
        orchestrator.delete_chat(AsyncMock(), chat_id="c1", requester=requester)
    )


async def _thread_messages(checkpointer: InMemorySaver) -> list[BaseMessage]:
    """체크포인터에 저장된 스레드 c1 메시지 조회(스레드 없으면 빈 목록)."""
    state = await checkpointer.aget_tuple({"configurable": {"thread_id": "c1"}})
    return state.checkpoint["channel_values"].get("messages", []) if state else []


def _assert_rolled_back_and_unlocked(
    deps: dict, graph: MagicMock, previous: BaseMessage
) -> None:
    """스레드가 턴 시작 전으로 복원되고, 저장 없이 잠금이 해제됐는지 확인."""
    _, update = graph.aupdate_state.call_args.args
    remove_all, restored = update["messages"]
    assert remove_all.type == "remove"
    assert restored is previous
    deps["chat_repository"].add_turn_messages.assert_not_awaited()
    deps["log_repository"].create_chat_usage_log.assert_not_awaited()
    deps["redis_client"].delete.assert_awaited_once_with(_LOCK_KEY)


# ---------------------------------------------------------------------------
# 픽스처
# ---------------------------------------------------------------------------


@pytest.fixture
def deps(session_factory) -> dict:
    """
    오케스트레이터 의존성 대역 생성

    기본값: get_chat = 요청자(id 1) 소유 채팅 c1, 턴 잠금 획득 성공.

    Returns:
        dict: AgentChatOrchestrator 생성자 인자
    """
    checkpointer = MagicMock()
    checkpointer.aprune = AsyncMock()
    checkpointer.adelete_thread = AsyncMock()
    chat_repository = AsyncMock()
    chat_repository.get_chat.return_value = _chat()
    redis_client = AsyncMock()
    redis_client.set_if_absent.return_value = True
    return {
        "chat_repository": chat_repository,
        "chat_model_registry": MagicMock(),
        "collection_meta_repository": AsyncMock(),
        "retrieval_service": AsyncMock(),
        "usage_stats_service": AsyncMock(),
        "log_repository": AsyncMock(),
        "langfuse_handler": None,
        "checkpointer": checkpointer,
        "redis_client": redis_client,
        "session_factory": session_factory,
    }


@pytest.fixture
def orchestrator(deps: dict) -> AgentChatOrchestrator:
    """대역 의존성으로 만든 오케스트레이터."""
    return AgentChatOrchestrator(**deps)


@pytest.fixture(autouse=True)
def no_web_search(monkeypatch: pytest.MonkeyPatch) -> None:
    """웹 검색 도구(외부 Tavily API)는 항상 생략."""
    monkeypatch.setattr(f"{_MODULE}.build_web_search_tool", lambda: None)


@pytest.fixture
def create_agent(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """
    create_agent 대역 등록(테스트가 return_value에 그래프 대역을 넣음)

    Returns:
        MagicMock: 패치된 create_agent
    """
    fake = MagicMock()
    monkeypatch.setattr(f"{_MODULE}.create_agent", fake)
    return fake


@pytest.fixture
def real_graph_orchestrator(
    deps: dict,
) -> Callable[..., AgentChatOrchestrator]:
    """
    실제 create_agent + InMemorySaver 그래프로 도는 오케스트레이터 빌더

    체크포인터는 deps["checkpointer"]로 접근한다.

    Returns:
        Callable[..., AgentChatOrchestrator]: (모델 응답 목록, 모델 클래스) → 오케스트레이터
    """

    def build(
        model_messages: list[AIMessage],
        model_class: type[_ToolCallingFakeModel] = _ToolCallingFakeModel,
    ) -> AgentChatOrchestrator:
        deps["checkpointer"] = InMemorySaver()
        deps["chat_model_registry"].resolve.return_value = model_class(
            messages=iter(model_messages)
        )
        return AgentChatOrchestrator(**deps)

    return build


@pytest.fixture
def hanging_retrieval(deps: dict) -> asyncio.Event:
    """
    문서 검색이 시작 신호를 보낸 뒤 끝나지 않도록 설정(도구 실행 중 취소 재현)

    Returns:
        asyncio.Event: 검색 도구 실행이 시작되면 set
    """
    tool_started = asyncio.Event()

    async def hang(*args: object, **kwargs: object) -> None:
        tool_started.set()
        await asyncio.Event().wait()

    deps["retrieval_service"].retrieve.side_effect = hang
    return tool_started


# ---------------------------------------------------------------------------
# create_chat
# ---------------------------------------------------------------------------


class TestCreateChat:
    def test_create_chat_success_with_valid_model_and_collection(
        self, orchestrator, deps
    ):
        """
        채팅 생성(성공) - 모델·컬렉션 매핑이 모두 유효

        입력 데이터
            - collection_name = "docs", chat_model = "gpt-4o-mini", 컬렉션 메타 존재

        예상 출력 데이터
            - 저장소가 만든 채팅 반환, 모델 등록 여부 확인 1회
        """
        deps[
            "collection_meta_repository"
        ].get_collection_metadata.return_value = MagicMock()
        expected_chat = _chat()
        deps["chat_repository"].create_chat.return_value = expected_chat

        result = asyncio.run(
            orchestrator.create_chat(
                AsyncMock(),
                collection_name="docs",
                chat_model="gpt-4o-mini",
                owner_id=1,
            )
        )

        assert result is expected_chat
        deps["chat_model_registry"].get_info.assert_called_once_with("gpt-4o-mini")

    def test_create_chat_success_with_no_collection(self, orchestrator, deps):
        """
        채팅 생성(성공) - 컬렉션 미지정(에이전트가 매 질의마다 선택)

        입력 데이터
            - collection_name = None

        예상 출력 데이터
            - 채팅 반환, 컬렉션 매핑 검증 생략
        """
        expected_chat = _chat(collection_name=None)
        deps["chat_repository"].create_chat.return_value = expected_chat

        result = asyncio.run(
            orchestrator.create_chat(
                AsyncMock(), collection_name=None, chat_model="gpt-4o-mini", owner_id=1
            )
        )

        assert result is expected_chat
        deps["collection_meta_repository"].get_collection_metadata.assert_not_awaited()

    def test_create_chat_failed_with_unsupported_model(self, orchestrator, deps):
        """
        채팅 생성(실패) - 미등록 채팅 모델

        입력 데이터
            - chat_model = "bad"(get_info가 UnsupportedChatModelError)

        예상 출력 데이터
            - raise UnsupportedChatModelError, 컬렉션 조회 없음
        """
        deps["chat_model_registry"].get_info.side_effect = UnsupportedChatModelError(
            message="chat model 'bad' is not registered", code_path="p"
        )

        with pytest.raises(UnsupportedChatModelError):
            asyncio.run(
                orchestrator.create_chat(
                    AsyncMock(), collection_name="docs", chat_model="bad", owner_id=1
                )
            )

        deps["collection_meta_repository"].get_collection_metadata.assert_not_awaited()

    def test_create_chat_failed_with_missing_collection_meta(self, orchestrator, deps):
        """
        채팅 생성(실패) - 지정한 컬렉션에 임베딩 모델 매핑이 없음

        입력 데이터
            - collection_name = "missing", 컬렉션 메타 조회 결과 None

        예상 출력 데이터
            - raise CollectionMetaNotFoundError, 채팅 생성 없음
        """
        deps["collection_meta_repository"].get_collection_metadata.return_value = None

        with pytest.raises(CollectionMetaNotFoundError):
            asyncio.run(
                orchestrator.create_chat(
                    AsyncMock(),
                    collection_name="missing",
                    chat_model="gpt-4o-mini",
                    owner_id=1,
                )
            )

        deps["chat_repository"].create_chat.assert_not_awaited()


# ---------------------------------------------------------------------------
# send_message
# ---------------------------------------------------------------------------


class TestSendMessage:
    def test_send_message_success_with_call_order(
        self, orchestrator, deps, create_agent, requester
    ):
        """
        메시지 전송(성공) - 인용 추출, usage 콜백 합산, 턴 단위 메시지 저장

        입력 데이터
            - 검색 도구 결과 1건 + 최종 답변 "답변"
            - usage 콜백: 채팅 모델 7+10 입력, 요약 모델 100 입력(모델별 집계)

        예상 출력 데이터
            - 답변 "답변", 인용 1건
            - 사용자+답변 메시지를 add_turn_messages 한 번으로 저장
            - 사용량 로그에 요약 토큰까지 합산(input 117, output 5+20, reasoning 2)
        """
        document = {
            "chunk_id": "c1",
            "document_id": "d1",
            "filename": "a.txt",
            "collection_name": "docs",
            "snippet": "본문",
        }
        messages = [
            HumanMessage(content="질문"),
            AIMessage(content=""),
            _tool_message(content=_results(document)),
            AIMessage(content="답변"),
        ]
        usage = {
            "gpt-4o-2024-08-06": _usage(17, 5, reasoning=2),
            "gpt-4o-mini-2024-07-18": _usage(100, 20),
        }
        create_agent.return_value = _fake_graph(messages, usage)

        result = _send(orchestrator, requester)

        assert result.content == "답변"
        assert len(result.citations) == 1
        assert result.citations[0].chunk_id == "c1"
        deps["chat_repository"].add_turn_messages.assert_awaited_once()
        turn = deps["chat_repository"].add_turn_messages.call_args.kwargs
        assert turn["chat_id"] == "c1"
        assert turn["query"] == "질문"
        assert turn["answer"] == "답변"
        assert turn["citations"][0]["chunk_id"] == "c1"
        usage_log = deps["log_repository"].create_chat_usage_log.call_args.kwargs
        assert usage_log["conversation_id"] == "c1"
        assert usage_log["input_tokens"] == 117
        assert usage_log["output_tokens"] == 25
        assert usage_log["reasoning_tokens"] == 2

    def test_send_message_success_with_tool_calls_saved_to_log(
        self, orchestrator, deps, create_agent, requester, caplog
    ):
        """
        메시지 전송(성공) - 도구 호출 이력 저장, INFO 로그에는 인자·이메일 미포함

        입력 데이터
            - search_documents(query="비밀 질의") 호출 1회

        예상 출력 데이터
            - agent_tool_call_logs에 이름+인자 저장
            - INFO 로그에 도구 인자와 요청자 이메일이 없음(id만)
        """
        tool_args = {"query": "비밀 질의", "collection_name": "docs"}
        messages = [
            HumanMessage(content="질문"),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_documents",
                        "args": tool_args,
                        "id": "call_1",
                        "type": "tool_call",
                    }
                ],
            ),
            _tool_message(content=_results(), tool_call_id="call_1"),
            AIMessage(content="답변"),
        ]
        create_agent.return_value = _fake_graph(messages)

        with caplog.at_level(logging.INFO, logger=_MODULE):
            _send(orchestrator, requester)

        tool_log = deps["log_repository"].create_agent_tool_call_logs.call_args.kwargs
        assert tool_log["tool_calls"] == [
            {"name": "search_documents", "args": tool_args}
        ]
        info_text = " ".join(
            record.getMessage()
            for record in caplog.records
            if record.name == _MODULE and record.levelno >= logging.INFO
        )
        assert "비밀 질의" not in info_text
        assert "a@b.com" not in info_text
        assert "search_documents" in info_text

    def test_send_message_success_with_langfuse_handler_included(
        self, deps, create_agent, requester
    ):
        """
        메시지 전송(성공) - Langfuse 핸들러와 usage 핸들러가 실행 콜백에 포함

        입력 데이터
            - langfuse_handler 설정됨

        예상 출력 데이터
            - callbacks에 langfuse 핸들러 + UsageMetadataCallbackHandler
            - metadata에 세션/유저 id
        """
        handler = MagicMock()
        orchestrator = AgentChatOrchestrator(**{**deps, "langfuse_handler": handler})
        graph = _fake_graph([AIMessage(content="답변")])
        create_agent.return_value = graph

        _send(orchestrator, requester)

        config = graph.ainvoke.call_args.kwargs["config"]
        assert config["callbacks"][0] is handler
        assert isinstance(config["callbacks"][1], UsageMetadataCallbackHandler)
        assert config["metadata"]["langfuse_session_id"] == "c1"
        assert config["metadata"]["langfuse_user_id"] == "1"

    def test_send_message_failed_with_missing_chat(self, orchestrator, deps, requester):
        """
        메시지 전송(실패) - 존재하지 않는 채팅

        입력 데이터
            - chat_id = "missing"(조회 결과 None)

        예상 출력 데이터
            - raise ChatNotFoundError(404), 잠금 시도 없음
        """
        deps["chat_repository"].get_chat.return_value = None

        with pytest.raises(ChatNotFoundError) as exc_info:
            _send(orchestrator, requester, chat_id="missing")

        assert exc_info.value.message == "Chat not found."
        deps["redis_client"].set_if_absent.assert_not_awaited()

    def test_send_message_failed_with_other_users_chat(
        self, orchestrator, deps, requester
    ):
        """
        메시지 전송(실패) - 다른 사용자의 채팅(IDOR 방지)

        입력 데이터
            - 채팅 owner_id = 99, 요청자 id = 1

        예상 출력 데이터
            - raise ChatAccessDeniedError(403)
            - 클라이언트에 노출되는 메시지에 user id·chat id 없음(KI-058)
        """
        deps["chat_repository"].get_chat.return_value = _chat(owner_id=99)

        with pytest.raises(ChatAccessDeniedError) as exc_info:
            _send(orchestrator, requester)

        assert exc_info.value.message == "You do not have access to this chat."

    def test_send_message_failed_with_turn_in_progress(
        self, orchestrator, deps, create_agent, requester
    ):
        """
        메시지 전송(실패) - 같은 채팅의 이전 턴이 진행 중(동시 전송)

        입력 데이터
            - Redis SET NX 실패(이미 잠금 존재)

        예상 출력 데이터
            - raise ChatTurnInProgressError(409), 메시지에 chat id 없음(ASCII 문구)
            - 에이전트 실행·메시지 저장 없음, 남의 잠금을 해제하지 않음
        """
        deps["redis_client"].set_if_absent.return_value = False

        with pytest.raises(ChatTurnInProgressError) as exc_info:
            _send(orchestrator, requester)

        assert "c1" not in exc_info.value.message
        assert exc_info.value.message.isascii()
        create_agent.assert_not_called()
        deps["chat_repository"].add_turn_messages.assert_not_awaited()
        deps["redis_client"].delete.assert_not_awaited()

    def test_send_message_failed_with_chat_deleted_after_lock(
        self, orchestrator, deps, create_agent, requester
    ):
        """
        메시지 전송(실패) - 잠금 대기 중 채팅이 삭제됨(전송·삭제 경합)

        입력 데이터
            - get_chat: 잠금 전 = 채팅, 잠금 후 재확인 = None

        예상 출력 데이터
            - raise ChatNotFoundError(404), 에이전트 미실행, 잠금 해제
        """
        deps["chat_repository"].get_chat.side_effect = [_chat(), None]

        with pytest.raises(ChatNotFoundError):
            _send(orchestrator, requester)

        create_agent.assert_not_called()
        deps["chat_repository"].add_turn_messages.assert_not_awaited()
        deps["redis_client"].delete.assert_awaited_once_with(_LOCK_KEY)

    def test_send_message_success_with_lock_acquired_and_released(
        self, orchestrator, deps, create_agent, requester
    ):
        """
        메시지 전송(성공) - 채팅별 잠금을 TTL과 함께 잡고 끝나면 해제

        입력 데이터
            - chat_id = "c1", 정상 턴

        예상 출력 데이터
            - set_if_absent("chat:turn-lock:c1", ex=TTL>턴 상한) 후 delete 같은 키
        """
        create_agent.return_value = _fake_graph([AIMessage(content="답변")])

        _send(orchestrator, requester)

        args, kwargs = deps["redis_client"].set_if_absent.call_args
        assert args[0] == _LOCK_KEY
        assert kwargs["ex"] == CHAT_TURN_LOCK_TTL_SECONDS
        assert CHAT_TURN_LOCK_TTL_SECONDS > CHAT_TURN_TIMEOUT_SECONDS
        deps["redis_client"].delete.assert_awaited_once_with(_LOCK_KEY)

    def test_send_message_failed_with_agent_error_rolls_back_and_releases_lock(
        self, orchestrator, deps, create_agent, requester
    ):
        """
        메시지 전송(실패) - 에이전트 실패 시 스레드를 턴 시작 전 메시지로 복원

        입력 데이터
            - 턴 시작 전 스레드 메시지 [이전 질문]
            - graph.ainvoke가 RuntimeError

        예상 출력 데이터
            - RuntimeError 전파
            - aupdate_state로 RemoveMessage(전체) + 이전 메시지 재기록
            - chat_messages·사용량 저장 없음, 잠금 해제
        """
        previous = HumanMessage(content="이전 질문", id="h0")
        graph = _fake_graph([], before=[previous])
        graph.ainvoke = AsyncMock(side_effect=RuntimeError("qdrant down"))
        create_agent.return_value = graph

        with pytest.raises(RuntimeError):
            _send(orchestrator, requester)

        config, _ = graph.aupdate_state.call_args.args
        assert config["configurable"] == {"thread_id": "c1"}
        _assert_rolled_back_and_unlocked(deps, graph, previous)

    def test_send_message_success_with_request_session_released_before_run(
        self, orchestrator, deps, create_agent, requester, monkeypatch
    ):
        """
        메시지 전송(성공) - 요청 세션 트랜잭션을 에이전트 실행 전에 종료

        입력 데이터
            - 요청 DB 세션(AsyncMock)

        예상 출력 데이터
            - db.commit()이 graph.ainvoke보다 먼저 호출(LLM 루프 동안 커넥션 미점유)
            - 도구 빌더에는 요청 세션이 아닌 세션 팩토리가 전달
        """
        calls: list[str] = []
        db = AsyncMock()
        db.commit.side_effect = lambda: calls.append("commit")
        graph = _fake_graph([AIMessage(content="답변")])
        original_ainvoke = graph.ainvoke.side_effect

        async def ainvoke(state: dict, config: dict, **kwargs: object) -> dict:
            calls.append("ainvoke")
            return await original_ainvoke(state, config, **kwargs)

        graph.ainvoke.side_effect = ainvoke
        create_agent.return_value = graph
        build_retrieval_tool = AsyncMock(return_value=MagicMock())
        monkeypatch.setattr(f"{_MODULE}.build_retrieval_tool", build_retrieval_tool)

        _send(orchestrator, requester, db=db)

        assert calls.index("commit") < calls.index("ainvoke")
        assert build_retrieval_tool.call_args.args[0] is deps["session_factory"]

    def test_send_message_success_with_checkpointer_thread_and_summarization(
        self, orchestrator, deps, create_agent, requester
    ):
        """
        메시지 전송(성공) - 체크포인터 스레드·요약 미들웨어·durability 설정

        입력 데이터
            - chat_id = "c1", query = "질문"

        예상 출력 데이터
            - 현재 질문만 입력, thread_id = chat_id, durability = "exit"
            - SummarizationMiddleware는 가장 싼 등록 모델(CHAT_SUMMARY_MODEL)로 요약
            - 성공 후 checkpointer.aprune(["c1"], strategy="keep_latest")
        """
        summary_model = MagicMock()
        deps["chat_model_registry"].resolve.side_effect = lambda name: (
            summary_model if name == CHAT_SUMMARY_MODEL else MagicMock()
        )
        graph = _fake_graph([HumanMessage(content="질문"), AIMessage(content="답변")])
        create_agent.return_value = graph

        _send(orchestrator, requester)

        agent_kwargs = create_agent.call_args.kwargs
        assert agent_kwargs["checkpointer"] is deps["checkpointer"]
        (summarizer,) = [
            m
            for m in agent_kwargs["middleware"]
            if isinstance(m, SummarizationMiddleware)
        ]
        assert summarizer.model is summary_model
        (state,) = graph.ainvoke.call_args.args
        assert state["messages"][0].content == "질문"
        run_kwargs = graph.ainvoke.call_args.kwargs
        assert run_kwargs["config"]["configurable"] == {"thread_id": "c1"}
        assert run_kwargs["durability"] == "exit"
        deps["checkpointer"].aprune.assert_awaited_once_with(
            ["c1"], strategy="keep_latest"
        )

    def test_send_message_success_with_prune_failure_ignored(
        self, orchestrator, deps, create_agent, requester
    ):
        """
        메시지 전송(성공) - 체크포인트 정리 실패는 턴 결과에 영향 없음

        입력 데이터
            - checkpointer.aprune이 NotImplementedError

        예상 출력 데이터
            - 답변 정상 반환, 메시지 저장 완료
        """
        deps["checkpointer"].aprune.side_effect = NotImplementedError
        create_agent.return_value = _fake_graph([AIMessage(content="답변")])

        result = _send(orchestrator, requester)

        assert result.content == "답변"
        deps["chat_repository"].add_turn_messages.assert_awaited_once()

    def test_send_message_success_with_only_current_turn_counted(
        self, orchestrator, create_agent, requester
    ):
        """
        메시지 전송(성공) - 이전 턴 메시지는 답변·인용 집계에서 제외

        입력 데이터
            - 턴 시작 전 스레드: [이전 질문(h0), 이전 답변(a0), 이전 도구 결과(t0)]
            - 실행 후 스레드: 이전 메시지 + [질문, 답변]

        예상 출력 데이터
            - 답변 "답변", 인용 없음(이전 도구 결과 제외)
        """
        before = [
            HumanMessage(content="이전 질문", id="h0"),
            AIMessage(content="이전 답변", id="a0"),
            _tool_message(
                content=_results({"chunk_id": "old", "filename": "a"}),
                tool_call_id="old",
                id="t0",
            ),
        ]
        messages = [*before, HumanMessage(content="질문"), AIMessage(content="답변")]
        create_agent.return_value = _fake_graph(messages, before=before)

        result = _send(orchestrator, requester)

        assert result.content == "답변"
        assert result.citations == []

    def test_send_message_success_with_turn_messages_kept_after_mid_turn_summary(
        self, orchestrator, create_agent, requester
    ):
        """
        메시지 전송(성공) - 턴 도중 요약으로 이번 질문이 잘려도 이번 턴 결과 집계

        입력 데이터
            - 턴 시작 전 스레드: [이전 질문(h0), 이전 답변(a0)]
            - 실행 후 스레드: [요약(HumanMessage, 새 id), 도구 결과, 답변](이번 질문 소실)

        예상 출력 데이터
            - 답변 "답변", 이번 턴 도구 결과의 인용 1건 유지
        """
        before = [
            HumanMessage(content="이전 질문", id="h0"),
            AIMessage(content="이전 답변", id="a0"),
        ]
        messages = [
            HumanMessage(content="요약: ...", id="summary"),
            _tool_message(
                content=_results({"chunk_id": "new", "filename": "b"}), id="t1"
            ),
            AIMessage(content="답변", id="a1"),
        ]
        create_agent.return_value = _fake_graph(messages, before=before)

        result = _send(orchestrator, requester)

        assert result.content == "답변"
        assert [c.chunk_id for c in result.citations] == ["new"]

    def test_send_message_failed_with_tool_error_leaves_no_dangling_tool_calls(
        self, real_graph_orchestrator, deps, requester
    ):
        """
        메시지 전송(실패→복구) - 실제 InMemorySaver 그래프로 실패 턴 원자성 검증(CR-012 F1)

        입력 데이터
            - 1턴: 정상 답변 "첫 답변"
            - 2턴: 모델이 search_documents tool_call → 검색이 RuntimeError
            - 3턴: 정상 답변 "셋째 답변"

        예상 출력 데이터
            - 2턴 RuntimeError, 스레드는 1턴 메시지 그대로(답 없는 tool_calls 없음)
            - 3턴 성공, 스레드 = [1턴 질문, 첫 답변, 3턴 질문, 셋째 답변]
            - chat_messages 저장은 성공한 1·3턴만
        """
        deps["retrieval_service"].retrieve.side_effect = RuntimeError("qdrant down")
        orchestrator = real_graph_orchestrator(
            [
                AIMessage(content="첫 답변"),
                AIMessage(content="", tool_calls=[_search_tool_call()]),
                AIMessage(content="셋째 답변"),
            ]
        )
        checkpointer = deps["checkpointer"]

        async def send(query: str) -> None:
            await orchestrator.send_message(
                AsyncMock(), chat_id="c1", query=query, requester=requester
            )

        async def scenario() -> tuple[list, list]:
            await send("첫 질문")
            with pytest.raises(RuntimeError):
                await send("둘째 질문")
            after_failure = await _thread_messages(checkpointer)
            await send("셋째 질문")
            return after_failure, await _thread_messages(checkpointer)

        after_failure, final_messages = asyncio.run(scenario())

        assert [m.content for m in after_failure] == ["첫 질문", "첫 답변"]
        assert [m.content for m in final_messages] == [
            "첫 질문",
            "첫 답변",
            "셋째 질문",
            "셋째 답변",
        ]
        assert not any(getattr(m, "tool_calls", None) for m in final_messages)
        saved_answers = [
            call.kwargs["answer"]
            for call in deps["chat_repository"].add_turn_messages.await_args_list
        ]
        assert saved_answers == ["첫 답변", "셋째 답변"]

    def test_send_message_success_with_unknown_collection_on_empty_catalog(
        self, real_graph_orchestrator, deps, requester
    ):
        """
        메시지 전송(성공) - 컬렉션 미고정 채팅, 빈 카탈로그에서 모델이 없는 컬렉션 선택(CI 재현)

        입력 데이터
            - 채팅 collection_name = None, 카탈로그 list_all = []
            - 모델 1차: search_documents(collection_name="") tool_call, 2차: "최종 답변"
            - retrieve는 실제처럼 CollectionMetaNotFoundError(호출되면 안 됨)

        예상 출력 데이터
            - 턴 성공, 답변 "최종 답변", retrieve 호출 없음
            - 스레드의 도구 결과는 "검색 실패: ..." 문자열
        """
        deps["chat_repository"].get_chat.return_value = _chat(collection_name=None)
        deps["collection_meta_repository"].list_all.return_value = []
        deps["retrieval_service"].retrieve.side_effect = CollectionMetaNotFoundError(
            message="meta 없음", code_path="test"
        )
        tool_call = _search_tool_call()
        tool_call["args"] = {"collection_name": "", "query": "q"}
        orchestrator = real_graph_orchestrator(
            [
                AIMessage(content="", tool_calls=[tool_call]),
                AIMessage(content="최종 답변"),
            ]
        )

        result = _send(orchestrator, requester)
        thread = asyncio.run(_thread_messages(deps["checkpointer"]))

        assert result.content == "최종 답변"
        deps["retrieval_service"].retrieve.assert_not_awaited()
        tool_results = [m.content for m in thread if isinstance(m, ToolMessage)]
        assert len(tool_results) == 1
        assert tool_results[0].startswith("검색 실패: '' 컬렉션이 없습니다")

    def test_send_message_failed_with_cancel_mid_tool_call_rolls_back(
        self, real_graph_orchestrator, deps, hanging_retrieval, requester
    ):
        """
        메시지 전송(실패) - 도구 실행 중 취소(배포 SIGTERM, 클라이언트 끊김) 시에도 롤백(CR-014 F1)

        입력 데이터
            - 실제 InMemorySaver 그래프, 모델이 search_documents tool_call
            - 검색 도구 실행 중 요청 task를 cancel

        예상 출력 데이터
            - CancelledError 전파
            - 스레드에 답 없는 tool_calls가 남지 않음(턴 시작 전 상태 = 빈 스레드)
            - Redis 잠금 해제, chat_messages 저장 없음
        """
        orchestrator = real_graph_orchestrator(
            [AIMessage(content="", tool_calls=[_search_tool_call()])]
        )

        async def scenario() -> list:
            task = asyncio.create_task(
                orchestrator.send_message(
                    AsyncMock(), chat_id="c1", query="질문", requester=requester
                )
            )
            await hanging_retrieval.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            return await _thread_messages(deps["checkpointer"])

        messages = asyncio.run(scenario())

        assert not any(getattr(m, "tool_calls", None) for m in messages)
        assert messages == []
        deps["redis_client"].delete.assert_awaited_once_with(_LOCK_KEY)
        deps["chat_repository"].add_turn_messages.assert_not_awaited()


# ---------------------------------------------------------------------------
# get_messages
# ---------------------------------------------------------------------------


class TestGetMessages:
    def test_get_messages_success_with_owner(self, orchestrator, deps, requester):
        """
        채팅 이력 조회(성공) - 소유자

        입력 데이터
            - chat_id = "c1", 요청자 = 소유자, 저장된 메시지 2건

        예상 출력 데이터
            - chat_model/collection_name + 메시지 2건(저장소 정렬 순서 그대로)
        """
        rows = [
            ChatMessage(chat_id="c1", role="user", content="질문", citations=None),
            ChatMessage(chat_id="c1", role="assistant", content="답변", citations=[]),
        ]
        deps["chat_repository"].list_messages.return_value = rows

        history = asyncio.run(
            orchestrator.get_messages(AsyncMock(), chat_id="c1", requester=requester)
        )

        assert history.chat_model == "gpt-4o-mini"
        assert history.collection_name == "docs"
        assert history.messages == rows

    @pytest.mark.parametrize(
        ("chat", "error"),
        [
            (None, ChatNotFoundError),
            (_chat(owner_id=99), ChatAccessDeniedError),
        ],
        ids=["missing_chat", "other_users_chat"],
    )
    def test_get_messages_failed_with_inaccessible_chat(
        self, orchestrator, deps, requester, chat, error
    ):
        """
        채팅 이력 조회(실패) - 존재하지 않는 채팅 / 다른 사용자의 채팅

        입력 데이터
            - get_chat = None / 채팅 owner_id = 99(요청자 id = 1)

        예상 출력 데이터
            - 각각 raise ChatNotFoundError(404) / ChatAccessDeniedError(403)
            - 메시지 조회 없음
        """
        deps["chat_repository"].get_chat.return_value = chat

        with pytest.raises(error):
            asyncio.run(
                orchestrator.get_messages(
                    AsyncMock(), chat_id="c1", requester=requester
                )
            )

        deps["chat_repository"].list_messages.assert_not_awaited()


# ---------------------------------------------------------------------------
# list_chats
# ---------------------------------------------------------------------------


class TestListChats:
    def test_list_chats_success_with_owner_and_limit(
        self, orchestrator, deps, requester
    ):
        """
        채팅 목록 조회(성공) - 요청자 소유 채팅만, 상한 100개

        입력 데이터
            - requester.id = 1, 저장소가 짧은 제목 1건 반환

        예상 출력 데이터
            - 저장소 호출 owner_id=1, limit=100, 제목은 그대로
        """
        deps["chat_repository"].list_chats.return_value = [_summary("c1", "짧은 질문")]

        chats = asyncio.run(orchestrator.list_chats(AsyncMock(), requester=requester))

        assert [chat.title for chat in chats] == ["짧은 질문"]
        kwargs = deps["chat_repository"].list_chats.call_args.kwargs
        assert (kwargs["owner_id"], kwargs["limit"]) == (1, 100)

    def test_list_chats_success_with_long_title_truncated(
        self, orchestrator, deps, requester
    ):
        """
        채팅 목록 조회(성공) - 60자 초과 제목은 60자 + "…"

        입력 데이터
            - 저장소 미리보기: 61자("가" * 61), 정확히 60자("나" * 60)

        예상 출력 데이터
            - "가" * 60 + "…", "나" * 60(그대로)
        """
        deps["chat_repository"].list_chats.return_value = [
            _summary("c1", "가" * 61),
            _summary("c2", "나" * 60),
        ]

        chats = asyncio.run(orchestrator.list_chats(AsyncMock(), requester=requester))

        assert [chat.title for chat in chats] == ["가" * 60 + "…", "나" * 60]

    def test_list_chats_success_with_chat_without_messages(
        self, orchestrator, deps, requester
    ):
        """
        채팅 목록 조회(성공) - 메시지 없는 채팅은 제목 null

        입력 데이터
            - 저장소 미리보기 None

        예상 출력 데이터
            - title = None
        """
        deps["chat_repository"].list_chats.return_value = [_summary("c1", None)]

        chats = asyncio.run(orchestrator.list_chats(AsyncMock(), requester=requester))

        assert chats[0].title is None


# ---------------------------------------------------------------------------
# delete_chat
# ---------------------------------------------------------------------------


class TestDeleteChat:
    def test_delete_chat_success_with_thread_and_row_deleted(
        self, orchestrator, deps, requester
    ):
        """
        채팅 삭제(성공) - 턴 잠금을 잡고 체크포인트 스레드 + chats 행 삭제 후 잠금 해제

        입력 데이터
            - chat_id = "c1", 소유자 요청

        예상 출력 데이터
            - adelete_thread("c1"), delete_chat("c1"), 잠금 키 chat:turn-lock:c1 획득·해제
        """
        _delete(orchestrator, requester)

        deps["checkpointer"].adelete_thread.assert_awaited_once_with("c1")
        assert deps["chat_repository"].delete_chat.call_args.args[1] == "c1"
        assert deps["redis_client"].set_if_absent.call_args.args[0] == _LOCK_KEY
        deps["redis_client"].delete.assert_awaited_once_with(_LOCK_KEY)

    def test_delete_chat_failed_with_turn_in_progress(
        self, orchestrator, deps, requester
    ):
        """
        채팅 삭제(실패) - 같은 채팅 턴 진행 중(잠금 보유)

        입력 데이터
            - set_if_absent = False

        예상 출력 데이터
            - ChatTurnInProgressError(409), 아무것도 삭제하지 않고 남의 잠금도 해제하지 않음
        """
        deps["redis_client"].set_if_absent.return_value = False

        with pytest.raises(ChatTurnInProgressError):
            _delete(orchestrator, requester)

        deps["checkpointer"].adelete_thread.assert_not_awaited()
        deps["chat_repository"].delete_chat.assert_not_awaited()
        deps["redis_client"].delete.assert_not_awaited()

    def test_delete_chat_failed_with_other_users_chat(
        self, orchestrator, deps, requester
    ):
        """
        채팅 삭제(실패) - 다른 사용자의 채팅

        입력 데이터
            - 채팅 owner_id = 2, 요청자 id = 1

        예상 출력 데이터
            - ChatAccessDeniedError(403), 잠금·삭제 없음
        """
        deps["chat_repository"].get_chat.return_value = _chat(owner_id=2)

        with pytest.raises(ChatAccessDeniedError):
            _delete(orchestrator, requester)

        deps["redis_client"].set_if_absent.assert_not_awaited()
        deps["chat_repository"].delete_chat.assert_not_awaited()

    def test_delete_chat_failed_with_already_deleted_chat(
        self, orchestrator, deps, requester
    ):
        """
        채팅 삭제(실패) - 이미 삭제된(없는) 채팅 재요청

        입력 데이터
            - get_chat = None (두 번째 삭제 요청)

        예상 출력 데이터
            - ChatNotFoundError(404), 추가 삭제 없음
        """
        deps["chat_repository"].get_chat.return_value = None

        with pytest.raises(ChatNotFoundError):
            _delete(orchestrator, requester)

        deps["checkpointer"].adelete_thread.assert_not_awaited()
        deps["chat_repository"].delete_chat.assert_not_awaited()

    def test_delete_chat_failed_with_checkpointer_error(
        self, orchestrator, deps, requester
    ):
        """
        채팅 삭제(실패) - 체크포인트 삭제 실패 시 chats 행은 남기고 잠금 해제(재시도 가능)

        입력 데이터
            - adelete_thread가 RuntimeError

        예상 출력 데이터
            - RuntimeError 전파, delete_chat 미호출, 잠금 해제
        """
        deps["checkpointer"].adelete_thread.side_effect = RuntimeError("pg down")

        with pytest.raises(RuntimeError):
            _delete(orchestrator, requester)

        deps["chat_repository"].delete_chat.assert_not_awaited()
        deps["redis_client"].delete.assert_awaited_once_with(_LOCK_KEY)

    def test_delete_chat_failed_with_chat_deleted_after_lock(
        self, orchestrator, deps, requester
    ):
        """
        채팅 삭제(실패) - 잠금 대기 중 다른 요청이 먼저 삭제함(중복 삭제 경합)

        입력 데이터
            - get_chat: 잠금 전 = 채팅, 잠금 후 재확인 = None

        예상 출력 데이터
            - ChatNotFoundError(404), 스레드·행 삭제 없음, 잠금 해제
        """
        deps["chat_repository"].get_chat.side_effect = [_chat(), None]

        with pytest.raises(ChatNotFoundError):
            _delete(orchestrator, requester)

        deps["checkpointer"].adelete_thread.assert_not_awaited()
        deps["chat_repository"].delete_chat.assert_not_awaited()
        deps["redis_client"].delete.assert_awaited_once_with(_LOCK_KEY)

    def test_delete_chat_success_with_read_transaction_ended_before_lock(
        self, orchestrator, deps, requester
    ):
        """
        채팅 삭제(성공) - 소유권 조회 트랜잭션을 잠금·스레드 삭제 전에 종료

        입력 데이터
            - 요청 DB 세션(AsyncMock)

        예상 출력 데이터
            - db.commit()이 잠금 획득과 adelete_thread보다 먼저 호출
        """
        calls: list[str] = []
        db = AsyncMock()
        db.commit.side_effect = lambda: calls.append("commit")
        deps["redis_client"].set_if_absent.side_effect = lambda *a, **k: (
            calls.append("lock") or True
        )
        deps["checkpointer"].adelete_thread.side_effect = lambda *a: calls.append(
            "adelete_thread"
        )

        asyncio.run(orchestrator.delete_chat(db, chat_id="c1", requester=requester))

        assert calls[0] == "commit"
        assert calls.index("commit", 1) < calls.index("adelete_thread")


# ---------------------------------------------------------------------------
# stream_message
# ---------------------------------------------------------------------------


class TestStreamMessage:
    def test_stream_message_success_with_tokens_then_done(
        self, orchestrator, deps, create_agent, requester
    ):
        """
        메시지 스트리밍(성공) - 모델 토큰을 순서대로 보낸 뒤 영속화하고 done 1회

        입력 데이터
            - model 노드 chunk "안녕", "하세요" + 빈 chunk(tool_call 조각)
            - 실행 후 스레드: [질문, 도구 결과(인용 1건), 답변 "안녕하세요"]
            - usage: 입력 7, 출력 5

        예상 출력 데이터
            - 이벤트 = token "안녕", token "하세요", done(답변 "안녕하세요", 인용 1건)
            - add_turn_messages·사용량 로그·체크포인트 정리 후 잠금 해제
            - astream은 stream_mode="messages", durability="exit"
        """
        messages = [
            HumanMessage(content="질문", id="h1"),
            _tool_message(
                content=_results({"chunk_id": "k1", "filename": "a"}), id="t1"
            ),
            AIMessage(content="안녕하세요", id="a1"),
        ]
        graph = _fake_stream_graph(
            [_model_chunk("안녕"), _model_chunk(""), _model_chunk("하세요")],
            messages,
            usage={"gpt-4o-mini": _usage(7, 5)},
        )
        create_agent.return_value = graph

        events = _stream(orchestrator, requester)

        assert [(e.event, e.content) for e in events[:-1]] == [
            ("token", "안녕"),
            ("token", "하세요"),
        ]
        done = events[-1]
        assert done.event == "done"
        assert done.result.content == "안녕하세요"
        assert [c.chunk_id for c in done.result.citations] == ["k1"]
        turn = deps["chat_repository"].add_turn_messages.call_args.kwargs
        assert (turn["query"], turn["answer"]) == ("질문", "안녕하세요")
        usage_log = deps["log_repository"].create_chat_usage_log.call_args.kwargs
        assert (usage_log["input_tokens"], usage_log["output_tokens"]) == (7, 5)
        deps["checkpointer"].aprune.assert_awaited_once_with(
            ["c1"], strategy="keep_latest"
        )
        deps["redis_client"].delete.assert_awaited_once_with(_LOCK_KEY)
        astream_kwargs = graph.astream.call_args.kwargs
        assert astream_kwargs["stream_mode"] == "messages"
        assert astream_kwargs["durability"] == "exit"
        graph.aupdate_state.assert_not_awaited()

    def test_stream_message_success_with_real_agent_graph(
        self, real_graph_orchestrator, deps, requester
    ):
        """
        메시지 스트리밍(성공) - 실제 create_agent + InMemorySaver 그래프

        입력 데이터
            - 가짜 모델(토큰 단위 스트리밍) 답변 "첫 답변 입니다"

        예상 출력 데이터
            - token 이어붙인 값 = "첫 답변 입니다", 마지막 이벤트 done(같은 답변)
            - 스레드 = [질문, 답변], add_turn_messages 1회
        """
        orchestrator = real_graph_orchestrator([AIMessage(content="첫 답변 입니다")])

        events = _stream(orchestrator, requester)
        thread = asyncio.run(_thread_messages(deps["checkpointer"]))

        tokens = [e.content for e in events if e.event == "token"]
        assert len(tokens) > 1
        assert "".join(tokens) == "첫 답변 입니다"
        assert [e.event for e in events][-1] == "done"
        assert events[-1].result.content == "첫 답변 입니다"
        assert [m.content for m in thread] == ["질문", "첫 답변 입니다"]
        deps["chat_repository"].add_turn_messages.assert_awaited_once()

    def test_stream_message_success_with_summarization_chunks_skipped(
        self, orchestrator, create_agent, requester
    ):
        """
        메시지 스트리밍(성공) - 요약 미들웨어·도구 노드 출력은 token으로 보내지 않음

        입력 데이터
            - SummarizationMiddleware.before_model 노드 chunk "요약문"
            - tools 노드 메시지 "도구 결과", model 노드 chunk "답변"

        예상 출력 데이터
            - token은 "답변" 1건뿐, 이어서 done
        """
        create_agent.return_value = _fake_stream_graph(
            [
                _model_chunk("요약문", node="SummarizationMiddleware.before_model"),
                (_tool_message(content="도구 결과"), {"langgraph_node": "tools"}),
                _model_chunk("답변"),
            ],
            [AIMessage(content="답변", id="a1")],
        )

        events = _stream(orchestrator, requester)

        assert [(e.event, e.content) for e in events] == [
            ("token", "답변"),
            ("done", ""),
        ]

    def test_stream_message_failed_with_app_exception_mid_stream(
        self, orchestrator, deps, create_agent, requester
    ):
        """
        메시지 스트리밍(실패) - 토큰 일부 전송 후 AppException

        입력 데이터
            - model chunk "부분" 후 UnsupportedChatModelError(message="모델 오류")
            - 턴 시작 전 스레드 [이전 질문]

        예상 출력 데이터
            - 이벤트 = token "부분", error "모델 오류"(done 없음)
            - 스레드 롤백, 메시지·사용량 저장 없음, 잠금 해제
        """
        previous = HumanMessage(content="이전 질문", id="h0")
        graph = _fake_stream_graph(
            [_model_chunk("부분")],
            [],
            before=[previous],
            error=UnsupportedChatModelError(message="모델 오류", code_path="p"),
        )
        create_agent.return_value = graph

        events = _stream(orchestrator, requester)

        assert [(e.event, e.content) for e in events] == [
            ("token", "부분"),
            ("error", "모델 오류"),
        ]
        _assert_rolled_back_and_unlocked(deps, graph, previous)

    def test_stream_message_failed_with_unexpected_error_hides_detail(
        self, orchestrator, deps, create_agent, requester
    ):
        """
        메시지 스트리밍(실패) - 예상하지 못한 예외는 일반 문구로만 노출

        입력 데이터
            - 첫 chunk 전에 RuntimeError("qdrant password=secret")

        예상 출력 데이터
            - 이벤트 = error "일시적으로 장애가 발생하였습니다." 1건
            - 스레드 롤백, 저장 없음, 잠금 해제
        """
        previous = HumanMessage(content="이전 질문", id="h0")
        graph = _fake_stream_graph(
            [], [], before=[previous], error=RuntimeError("qdrant password=secret")
        )
        create_agent.return_value = graph

        events = _stream(orchestrator, requester)

        assert [(e.event, e.content) for e in events] == [
            ("error", "일시적으로 장애가 발생하였습니다.")
        ]
        _assert_rolled_back_and_unlocked(deps, graph, previous)

    def test_stream_message_failed_with_persistence_error(
        self, orchestrator, deps, create_agent, requester
    ):
        """
        메시지 스트리밍(실패) - 스트림은 끝났지만 메시지 저장 실패

        입력 데이터
            - model chunk "답변" 정상, add_turn_messages가 RuntimeError

        예상 출력 데이터
            - 이벤트 = token "답변", error 일반 문구(done 없음), 스레드 롤백, 잠금 해제
        """
        deps["chat_repository"].add_turn_messages.side_effect = RuntimeError("db down")
        graph = _fake_stream_graph([_model_chunk("답변")], [AIMessage(content="답변")])
        create_agent.return_value = graph

        events = _stream(orchestrator, requester)

        assert [e.event for e in events] == ["token", "error"]
        graph.aupdate_state.assert_awaited_once()
        deps["redis_client"].delete.assert_awaited_once_with(_LOCK_KEY)

    @pytest.mark.parametrize(
        ("chat", "acquired", "error"),
        [
            (None, True, ChatNotFoundError),
            (_chat(owner_id=99), True, ChatAccessDeniedError),
            (_chat(), False, ChatTurnInProgressError),
        ],
        ids=["missing_chat", "other_users_chat", "turn_in_progress"],
    )
    def test_stream_message_failed_with_pre_stream_error(
        self, orchestrator, deps, create_agent, requester, chat, acquired, error
    ):
        """
        메시지 스트리밍(실패) - 스트림 시작 전 검증 실패(없는 채팅/남의 채팅/턴 진행 중)

        입력 데이터
            - 각각 get_chat = None / owner_id 99 / Redis SET NX 실패

        예상 출력 데이터
            - stream_message 호출 자체가 404/403/409 예외(스트림 미반환)
            - 에이전트 미실행, 남의 잠금 미해제
        """
        deps["chat_repository"].get_chat.return_value = chat
        deps["redis_client"].set_if_absent.return_value = acquired

        with pytest.raises(error):
            _open_stream(orchestrator, requester)

        create_agent.assert_not_called()
        deps["redis_client"].delete.assert_not_awaited()

    def test_stream_message_failed_with_chat_deleted_after_lock(
        self, orchestrator, deps, create_agent, requester
    ):
        """
        메시지 스트리밍(실패) - 잠금 대기 중 채팅 삭제

        입력 데이터
            - get_chat: 잠금 전 = 채팅, 잠금 후 재확인 = None

        예상 출력 데이터
            - raise ChatNotFoundError(404), 에이전트 미실행, 잡은 잠금은 즉시 해제
        """
        deps["chat_repository"].get_chat.side_effect = [_chat(), None]

        with pytest.raises(ChatNotFoundError):
            _open_stream(orchestrator, requester)

        create_agent.assert_not_called()
        deps["redis_client"].delete.assert_awaited_once_with(_LOCK_KEY)

    def test_stream_message_failed_with_consumer_cancelled_mid_tool_call(
        self, real_graph_orchestrator, deps, hanging_retrieval, requester
    ):
        """
        메시지 스트리밍(실패) - 도구 실행 중 스트림 소비 task 취소(클라이언트 끊김)

        입력 데이터
            - 실제 InMemorySaver 그래프, 모델이 search_documents tool_call
            - 검색 도구 실행 중 스트림을 소비하던 task를 cancel

        예상 출력 데이터
            - CancelledError 전파, 스레드 = 턴 시작 전(빈 스레드, 답 없는 tool_calls 없음)
            - 잠금 해제, chat_messages 저장 없음
        """
        orchestrator = real_graph_orchestrator(
            [AIMessage(content="", tool_calls=[_search_tool_call()])],
            model_class=_ToolCallStreamingFakeModel,
        )

        async def scenario() -> list:
            events = await orchestrator.stream_message(
                AsyncMock(), chat_id="c1", query="질문", requester=requester
            )
            task = asyncio.create_task(_collect(events))
            await hanging_retrieval.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            return await _thread_messages(deps["checkpointer"])

        thread = asyncio.run(scenario())

        assert thread == []
        deps["redis_client"].delete.assert_awaited_once_with(_LOCK_KEY)
        deps["chat_repository"].add_turn_messages.assert_not_awaited()

    def test_stream_message_failed_with_stream_closed_after_first_token(
        self, orchestrator, deps, create_agent, requester
    ):
        """
        메시지 스트리밍(실패) - 첫 토큰 수신 후 스트림을 닫음(Starlette가 끊긴 응답을 닫는 경로)

        입력 데이터
            - model chunk "부분", "나머지" 중 "부분"만 받고 aclose()
            - 턴 시작 전 스레드 [이전 질문]

        예상 출력 데이터
            - 스레드 롤백, 저장 없음, 잠금 해제
        """
        previous = HumanMessage(content="이전 질문", id="h0")
        graph = _fake_stream_graph(
            [_model_chunk("부분"), _model_chunk("나머지")], [], before=[previous]
        )
        create_agent.return_value = graph

        async def scenario() -> str:
            events = await orchestrator.stream_message(
                AsyncMock(), chat_id="c1", query="질문", requester=requester
            )
            first = await anext(events)
            await events.aclose()
            return first.content

        first = asyncio.run(scenario())

        assert first == "부분"
        _assert_rolled_back_and_unlocked(deps, graph, previous)

    def test_stream_message_failed_with_anyio_cancel_scope_after_first_token(
        self, orchestrator, deps, create_agent, requester, caplog
    ):
        """
        메시지 스트리밍(실패) - 첫 토큰 후 anyio cancel scope 취소(uvicorn spec 2.3 + Starlette 끊김 경로)

        입력 데이터
            - 그래프: "부분" chunk 후 LLM 대기(끝나지 않음), 턴 시작 전 스레드 [이전 질문]
            - 롤백(aupdate_state)·잠금 해제(redis.delete)가 한 번 양보(await) 후 완료
            - 소비 task를 task group의 cancel scope로 취소(재-await마다 다시 취소되는 level 방식)

        예상 출력 데이터
            - 롤백·잠금 해제 모두 완료, 저장 없음
            - 끊김 로그는 WARNING(ERROR traceback 없음)
        """
        previous = HumanMessage(content="이전 질문", id="h0")
        graph = _fake_stream_graph([], [], before=[previous])
        first_token = asyncio.Event()
        done: list[str] = []

        async def hanging_astream(state: dict, config: dict, **kwargs: object):
            yield _model_chunk("부분")
            await asyncio.Event().wait()

        async def rollback(*args: object, **kwargs: object) -> None:
            await asyncio.sleep(0)
            done.append("rolled back")

        async def unlock(*args: object, **kwargs: object) -> None:
            await asyncio.sleep(0)
            done.append("unlocked")

        graph.astream = MagicMock(side_effect=hanging_astream)
        graph.aupdate_state = AsyncMock(side_effect=rollback)
        deps["redis_client"].delete.side_effect = unlock
        create_agent.return_value = graph

        async def scenario() -> None:
            events = await orchestrator.stream_message(
                AsyncMock(), chat_id="c1", query="질문", requester=requester
            )

            async def consume() -> None:
                async for _ in events:
                    first_token.set()

            async with anyio.create_task_group() as task_group:
                task_group.start_soon(consume)
                await first_token.wait()
                task_group.cancel_scope.cancel()

        with caplog.at_level(logging.WARNING, logger=_MODULE):
            asyncio.run(scenario())

        assert done == ["rolled back", "unlocked"]
        _assert_rolled_back_and_unlocked(deps, graph, previous)
        assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
        assert any(r.levelno == logging.WARNING for r in caplog.records)


# ---------------------------------------------------------------------------
# _extract_citations
# ---------------------------------------------------------------------------


class TestExtractCitations:
    def test_extract_citations_success_with_document_and_web_sources(self):
        """
        인용 추출(성공) - 문서·웹·arXiv 검색 결과를 모두 인용으로 변환, 중복 제거

        입력 데이터
            - search_documents 결과 2건(같은 chunk_id c1 중복)
            - tavily_search 결과 1건, arxiv_search 결과 1건

        예상 출력 데이터
            - 인용 3건: document(c1), web(뉴스 제목), web(A Great Paper)
        """
        document = {
            "chunk_id": "c1",
            "document_id": "d1",
            "filename": "a.txt",
            "collection_name": "docs",
            "snippet": "본문",
        }
        messages = [
            _tool_message(
                name="search_documents", content=_results(document, document)
            ),
            _tool_message(
                name="tavily_search",
                content=_results(
                    {
                        "title": "뉴스 제목",
                        "url": "https://example.com",
                        "content": "웹 검색 내용",
                    }
                ),
            ),
            _tool_message(
                name="arxiv_search",
                content=_results(
                    {
                        "title": "A Great Paper",
                        "url": "http://arxiv.org/abs/1234.5678v1",
                        "content": "초록 내용",
                    }
                ),
            ),
        ]

        citations = _extract_citations(messages)

        assert len(citations) == 3
        doc_citation = next(c for c in citations if c.source_type == "document")
        web_citation = next(c for c in citations if c.url == "https://example.com")
        arxiv_citation = next(
            c for c in citations if c.url == "http://arxiv.org/abs/1234.5678v1"
        )
        assert doc_citation.chunk_id == "c1"
        assert web_citation.title == "뉴스 제목"
        assert arxiv_citation.source_type == "web"
        assert arxiv_citation.title == "A Great Paper"

    def test_extract_citations_success_with_missing_fields_defaulted(self):
        """
        인용 추출(성공) - 누락 필드는 기본값, 식별자 없는 결과는 제외

        입력 데이터
            - search_documents: chunk_id만 있는 결과 1건 + chunk_id 없는 결과 1건
            - tavily_search: title 없고 content 500자인 결과 1건 + url 없는 결과 1건

        예상 출력 데이터
            - 인용 2건
            - 문서 title = "(unknown)", snippet = ""
            - 웹 title = url, snippet = content 앞 300자
        """
        messages = [
            _tool_message(
                name="search_documents",
                content=_results({"chunk_id": "c9"}, {"filename": "no-id.txt"}),
            ),
            _tool_message(
                name="tavily_search",
                content=_results(
                    {"url": "https://a.example", "content": "가" * 500},
                    {"title": "url 없음"},
                ),
            ),
        ]

        citations = _extract_citations(messages)

        assert len(citations) == 2
        document, web = citations
        assert (document.title, document.snippet) == ("(unknown)", "")
        assert web.title == "https://a.example"
        assert web.snippet == "가" * 300

    def test_extract_citations_failed_with_unparsable_or_unknown_messages(self):
        """
        인용 추출(실패) - 인용으로 쓸 수 없는 메시지만 있음

        입력 데이터
            - HumanMessage, AIMessage(도구 결과 아님)
            - JSON이 아닌 search_documents 결과
            - 인용 대상이 아닌 도구(calculate)의 results JSON

        예상 출력 데이터
            - 빈 인용 목록
        """
        messages = [
            HumanMessage(content="질문"),
            AIMessage(content="답변"),
            _tool_message(name="search_documents", content="not json"),
            _tool_message(name="calculate", content=_results({"chunk_id": "x"})),
        ]

        assert _extract_citations(messages) == []
