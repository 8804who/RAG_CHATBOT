import asyncio
import json
import time

import httpx2
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_openai import ChatOpenAI
from openai import AsyncOpenAI, InternalServerError

import mock_llm

SEARCH_TOOL = {
    "type": "function",
    "function": {
        "name": "search_documents",
        "description": "문서 검색",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
}


ANSWER = "[mock] 검색 결과를 바탕으로 한 답변입니다. [1]"
TOOL_CALL_ID = "call_test"


def _transport(raise_app_exceptions: bool = True) -> httpx2.ASGITransport:
    """
    mock 앱에 직접 붙는 ASGI 전송 계층 생성

    Parameters:
        raise_app_exceptions(bool): 앱 예외(연결 끊기)를 클라이언트로 올릴지 여부

    Returns:
        httpx2.ASGITransport: 전송 계층
    """
    return httpx2.ASGITransport(
        app=mock_llm.app, raise_app_exceptions=raise_app_exceptions
    )


def _answer_messages(question: str) -> list[dict]:
    """
    search_documents 결과까지 받은 상태의 대화 메시지 생성 (답변 단계 요청용)

    Parameters:
        question(str): 사용자 질문

    Returns:
        messages(list[dict]): user → assistant tool_call → tool 메시지
    """
    return [
        {"role": "user", "content": question},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": TOOL_CALL_ID,
                    "type": "function",
                    "function": {
                        "name": "search_documents",
                        "arguments": json.dumps({"query": question}),
                    },
                }
            ],
        },
        {"role": "tool", "tool_call_id": TOOL_CALL_ID, "content": "검색 결과"},
    ]


def _chat_model() -> ChatOpenAI:
    """
    백엔드와 같은 설정(stream_usage)으로 mock에 붙는 LangChain 채팅 모델 생성

    Returns:
        ChatOpenAI: search_documents가 바인딩된 채팅 모델
    """
    return ChatOpenAI(
        model="gpt-4o-mini",
        api_key="sk-mock",
        base_url="http://mock/v1",
        max_retries=0,
        stream_usage=True,
        http_async_client=httpx2.AsyncClient(transport=_transport()),
    ).bind_tools([SEARCH_TOOL])


async def _raw_stream(messages: list[dict], raise_app_exceptions: bool = True) -> list:
    """
    스트리밍 요청을 보내 SSE `data:` 값 목록 수집 (JSON은 dict, 그 외는 문자열)

    Parameters:
        messages(list[dict]): 대화 메시지
        raise_app_exceptions(bool): 앱 예외(연결 끊기)를 클라이언트로 올릴지 여부

    Returns:
        events(list): SSE data 값 목록
    """
    async with httpx2.AsyncClient(
        transport=_transport(raise_app_exceptions), base_url="http://mock"
    ) as client:
        resp = await client.post(
            "/v1/chat/completions",
            json={
                "model": "gpt-4o-mini",
                "messages": messages,
                "tools": [SEARCH_TOOL],
                "stream": True,
                "stream_options": {"include_usage": True},
            },
        )
    events = []
    for line in resp.text.splitlines():
        if not line.startswith("data: "):
            continue
        data = line.removeprefix("data: ")
        events.append(data if data == "[DONE]" else json.loads(data))
    return events


def _client() -> AsyncOpenAI:
    """
    mock 앱에 ASGI로 직접 붙는 OpenAI 비동기 클라이언트 생성 (재시도 없음)

    Returns:
        AsyncOpenAI: 테스트용 클라이언트
    """
    return AsyncOpenAI(
        api_key="sk-mock",
        base_url="http://mock/v1",
        max_retries=0,
        http_client=httpx2.AsyncClient(transport=_transport()),
    )


def test_chat_completions_success_with_first_call_returns_search_tool_call():
    """
    chat completion 비스트리밍 첫 호출(성공)

    입력 데이터
        - user 메시지 1개, tools = [search_documents], stream = false

    예상 출력 데이터
        - finish_reason = tool_calls, search_documents 호출 인자 query = 사용자 질문
    """
    completion = asyncio.run(
        _client().chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": "휴가 규정 알려줘"}],
            tools=[SEARCH_TOOL],
        )
    )

    choice = completion.choices[0]
    assert choice.finish_reason == "tool_calls"
    call = choice.message.tool_calls[0]
    assert call.function.name == "search_documents"
    assert json.loads(call.function.arguments) == {"query": "휴가 규정 알려줘"}


def test_chat_completions_success_with_tool_result_returns_answer():
    """
    chat completion 비스트리밍 답변 단계(성공)

    입력 데이터
        - user → assistant tool_call → tool 메시지, stream = false

    예상 출력 데이터
        - finish_reason = stop, content = 고정 답변, usage 포함
    """
    completion = asyncio.run(
        _client().chat.completions.create(
            model="gpt-4o-mini",
            messages=_answer_messages("휴가 규정 알려줘"),
            tools=[SEARCH_TOOL],
        )
    )

    assert completion.choices[0].finish_reason == "stop"
    assert completion.choices[0].message.content == ANSWER
    assert completion.usage.total_tokens > 0


def test_chat_completions_success_with_stream_tool_call_parsed_by_chat_openai():
    """
    chat completion 스트리밍 첫 호출(성공) - 백엔드와 같은 ChatOpenAI로 파싱

    입력 데이터
        - HumanMessage 1개, stream (astream), stream_usage = True

    예상 출력 데이터
        - 합친 chunk의 tool_calls = search_documents(query = 질문), usage_metadata 포함
    """

    async def run() -> AIMessage:
        merged = None
        async for chunk in _chat_model().astream([HumanMessage("휴가 규정 알려줘")]):
            merged = chunk if merged is None else merged + chunk
        return merged

    merged = asyncio.run(run())

    assert merged.tool_calls[0]["name"] == "search_documents"
    assert merged.tool_calls[0]["args"] == {"query": "휴가 규정 알려줘"}
    assert merged.usage_metadata["total_tokens"] > 0


def test_chat_completions_success_with_stream_answer_parsed_by_chat_openai():
    """
    chat completion 스트리밍 답변 단계(성공) - 백엔드와 같은 ChatOpenAI로 파싱

    입력 데이터
        - HumanMessage → AIMessage(tool_call) → ToolMessage, stream (astream)

    예상 출력 데이터
        - content delta 3개 이상, 합친 content = 고정 답변, usage_metadata 포함
    """
    messages = [
        HumanMessage("휴가 규정 알려줘"),
        AIMessage(
            "",
            tool_calls=[
                {
                    "id": TOOL_CALL_ID,
                    "name": "search_documents",
                    "args": {"query": "휴가 규정 알려줘"},
                }
            ],
        ),
        ToolMessage("검색 결과", tool_call_id=TOOL_CALL_ID),
    ]

    async def run() -> list:
        return [chunk async for chunk in _chat_model().astream(messages)]

    chunks = asyncio.run(run())
    merged = chunks[0]
    for chunk in chunks[1:]:
        merged = merged + chunk

    assert len([c for c in chunks if c.content]) >= 3
    assert merged.content == ANSWER
    assert merged.usage_metadata["total_tokens"] > 0


def test_chat_completions_success_with_stream_ends_with_usage_and_done():
    """
    chat completion 스트리밍 답변 단계 SSE 형식(성공)

    입력 데이터
        - 답변 단계 메시지, stream = true, include_usage = true

    예상 출력 데이터
        - finish_reason = stop chunk → choices 비고 usage만 있는 chunk → [DONE] 순서
    """
    events = asyncio.run(_raw_stream(_answer_messages("휴가 규정 알려줘")))

    assert events[-1] == "[DONE]"
    assert events[-2]["choices"] == [] and events[-2]["usage"]["total_tokens"] > 0
    assert events[-3]["choices"][0]["finish_reason"] == "stop"


_LLM_500_QUESTION = "질문 [e2e:llm-500]"


@pytest.mark.parametrize(
    "messages",
    [
        [{"role": "user", "content": _LLM_500_QUESTION}],
        _answer_messages(_LLM_500_QUESTION),
    ],
    ids=["first_call", "answer_step"],
)
def test_chat_completions_failed_with_llm_500_marker(messages):
    """
    chat completion 강제 실패(실패) - [e2e:llm-500] 마커

    입력 데이터
        - 최신 user 메시지에 [e2e:llm-500] 포함 (첫 호출 / 답변 단계)

    예상 출력 데이터
        - 두 경우 모두 HTTP 500 (InternalServerError)
    """
    with pytest.raises(InternalServerError):
        asyncio.run(
            _client().chat.completions.create(
                model="gpt-4o-mini", messages=messages, tools=[SEARCH_TOOL]
            )
        )


def test_chat_completions_success_with_marker_only_in_earlier_user_message():
    """
    chat completion 이전 턴 마커 무시(성공) - 최신 user 메시지에는 마커 없음

    입력 데이터
        - user "[e2e:llm-500]" → assistant 답변 → user "정상 질문" (첫 호출)

    예상 출력 데이터
        - HTTP 500이 아니라 정상 응답, search_documents 인자 query = "정상 질문"
    """
    completion = asyncio.run(
        _client().chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "user", "content": "이전 질문 [e2e:llm-500]"},
                {"role": "assistant", "content": "이전 답변"},
                {"role": "user", "content": "정상 질문"},
            ],
            tools=[SEARCH_TOOL],
        )
    )

    call = completion.choices[0].message.tool_calls[0]
    assert json.loads(call.function.arguments) == {"query": "정상 질문"}


def test_chat_completions_failed_with_stream_cut_marker_sends_two_deltas():
    """
    chat completion 스트림 중단(실패) - [e2e:stream-cut] 마커, 보낸 내용 확인

    입력 데이터
        - 답변 단계 메시지, 질문에 [e2e:stream-cut] 포함, stream = true

    예상 출력 데이터
        - content delta 2개만 오고 finish_reason, usage, [DONE] 없음
    """
    events = asyncio.run(
        _raw_stream(
            _answer_messages("질문 [e2e:stream-cut]"), raise_app_exceptions=False
        )
    )

    assert "[DONE]" not in events
    assert len([e for e in events if e["choices"][0]["delta"].get("content")]) == 2
    assert all(e["choices"][0]["finish_reason"] is None for e in events)


def test_chat_completions_failed_with_stream_cut_marker_aborts_connection():
    """
    chat completion 스트림 중단(실패) - [e2e:stream-cut] 마커, 연결 끊김 확인

    입력 데이터
        - 답변 단계 메시지, 질문에 [e2e:stream-cut] 포함, stream = true

    예상 출력 데이터
        - 정상 종료가 아니라 연결이 비정상 종료됨 (앱 예외가 클라이언트로 전파)
    """
    with pytest.raises(ConnectionAbortedError):
        asyncio.run(_raw_stream(_answer_messages("질문 [e2e:stream-cut]")))


def test_chat_completions_success_with_slow_marker_delays_answer(monkeypatch):
    """
    chat completion 지연 응답(성공) - [e2e:slow] 마커

    입력 데이터
        - 답변 단계 메시지, 질문에 [e2e:slow] 포함, SLOW_MS = 300

    예상 출력 데이터
        - 0.3초 이상 걸린 뒤 고정 답변 반환
    """
    monkeypatch.setattr(mock_llm, "SLOW_MS", 300)
    started = time.monotonic()

    completion = asyncio.run(
        _client().chat.completions.create(
            model="gpt-4o-mini",
            messages=_answer_messages("질문 [e2e:slow]"),
            tools=[SEARCH_TOOL],
        )
    )

    assert time.monotonic() - started >= 0.3
    assert completion.choices[0].message.content == ANSWER


def test_embeddings_success_with_small_model_dim():
    """
    임베딩 생성(성공) - text-embedding-3-small

    입력 데이터
        - input = 문장 2개

    예상 출력 데이터
        - 벡터 2개, 각 1536차원, index 0/1
    """
    resp = asyncio.run(
        _client().embeddings.create(model="text-embedding-3-small", input=["가", "나"])
    )

    assert [d.index for d in resp.data] == [0, 1]
    assert all(len(d.embedding) == 1536 for d in resp.data)


def test_embeddings_success_with_large_model_dim_and_deterministic_vector():
    """
    임베딩 생성(성공) - text-embedding-3-large, 같은 입력 재요청

    입력 데이터
        - input = "같은 문장" 을 두 번 요청, 다른 문장 1회

    예상 출력 데이터
        - 3072차원, 같은 입력은 같은 벡터, 다른 입력은 다른 벡터
    """

    async def embed(text: str) -> list[float]:
        resp = await _client().embeddings.create(
            model="text-embedding-3-large", input=text
        )
        return resp.data[0].embedding

    first = asyncio.run(embed("같은 문장"))

    assert len(first) == 3072
    assert asyncio.run(embed("같은 문장")) == first
    assert asyncio.run(embed("다른 문장")) != first


def test_embeddings_failed_with_embed_fail_marker():
    """
    임베딩 강제 실패(실패) - [e2e:embed-fail] 마커

    입력 데이터
        - input 중 하나에 [e2e:embed-fail] 포함

    예상 출력 데이터
        - HTTP 500 (InternalServerError)
    """
    with pytest.raises(InternalServerError):
        asyncio.run(
            _client().embeddings.create(
                model="text-embedding-3-small", input=["정상", "청크 [e2e:embed-fail]"]
            )
        )
