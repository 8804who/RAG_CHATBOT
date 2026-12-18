"""
UI E2E용 OpenAI 호환 mock 서버 (/v1/chat/completions, /v1/embeddings). OpenAI 비용 없이 전체 스택을 돌리고 실패를 골라 낸다.

에이전트 1턴 = 모델 호출 2회를 흉내낸다 (비스트리밍, stream=true 모두 지원):
  1) tool 결과가 아직 없으면 search_documents tool_call 반환 (routed 모드면 첫 컬렉션 선택)
  2) tool 결과를 받으면 고정 답변 `[mock] 검색 결과를 바탕으로 한 답변입니다. [1]` 반환
     스트리밍이면 content delta 3개 이상 → finish_reason chunk → usage chunk → `data: [DONE]`
임베딩은 입력 문자열로 시드한 결정적 벡터 (small 1536 / large 3072 차원).

마커 (chat은 최신 user 메시지, embeddings는 아무 input에 부분 문자열로 포함):
  | 마커               | 동작                                                                  |
  |--------------------|-----------------------------------------------------------------------|
  | [e2e:llm-500]      | 모든 chat 호출 HTTP 500                                               |
  | [e2e:stream-cut]   | 답변 스트림이 content delta 2개 후 연결 끊김 (finish_reason/[DONE] 없음) |
  | [e2e:slow]         | 답변 단계에서 MOCK_SLOW_MS(기본 8000) 만큼 대기 후 답변                 |
  | [e2e:embed-fail]   | embeddings 호출 HTTP 500                                              |

환경 변수: MOCK_PORT(기본 9100), MOCK_LATENCY_MS(기본 0, 모든 chat 호출 지연), MOCK_SLOW_MS(기본 8000)

로컬 실행 (backend/app의 uv 환경 사용, 127.0.0.1에만 바인딩):
  cd backend/app && uv run python ../../e2e/mock/mock_llm.py
백엔드는 OPENAI_BASE_URL=http://localhost:9100/v1 OPENAI_API_KEY=sk-mock 으로 붙인다.

Docker 실행 (저장소 루트, 실제 비밀값 불필요. docker.env는 system/service 양쪽이 공유하는
Postgres/Redis 계정이며 CI에서는 더미 값으로 만든다. QDRANT__SERVICE__API_KEY는 비워 둔다):
  docker compose -f system-docker-compose.yaml up -d postgres redis qdrant kafka
  docker compose -f service-docker-compose.yaml -f e2e/mock/docker-compose.e2e.yaml up -d --build
  # 정리: 위 두 명령의 up 대신 down -v
override는 mock-llm 서비스(호스트 :9100 공개, healthcheck)를 추가하고 api/ingest-worker의 OpenAI·OAuth·세션
설정을 더미 값으로 덮어쓴다 (e2e/mock/docker-compose.e2e.yaml). api/ingest-worker의 env_file은
`!override`로 docker.env(선택)만 남기므로 backend/app/.env 없이도 뜬다. Docker Compose 2.24 이상 필요.
"""

import asyncio
import json
import os
import random
import re
import time
import uuid
from collections.abc import AsyncIterator

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

LATENCY_MS = int(os.getenv("MOCK_LATENCY_MS", "0"))
SLOW_MS = int(os.getenv("MOCK_SLOW_MS", "8000"))
EMBED_DIMS = {"text-embedding-3-small": 1536, "text-embedding-3-large": 3072}
RETRIEVAL_TOOL = "search_documents"
ANSWER = "[mock] 검색 결과를 바탕으로 한 답변입니다. [1]"
# 답변 스트리밍 delta 조각 수 (계약상 3개 이상)
ANSWER_DELTA_COUNT = 4
STREAM_CUT_AFTER_DELTAS = 2

MARKER_LLM_500 = "[e2e:llm-500]"
MARKER_STREAM_CUT = "[e2e:stream-cut]"
MARKER_SLOW = "[e2e:slow]"
MARKER_EMBED_FAIL = "[e2e:embed-fail]"

app = FastAPI()


def _text(content: str | list | None) -> str:
    """
    메시지 content를 문자열로 변환 (content part 배열이면 text만 이어 붙임)

    Parameters:
        content(str | list | None): OpenAI 메시지 content

    Returns:
        text(str): 문자열 content
    """
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return content or ""


def _server_error(message: str) -> JSONResponse:
    """
    OpenAI 오류 형식의 HTTP 500 응답 생성

    Parameters:
        message(str): 오류 메시지

    Returns:
        JSONResponse: 500 응답
    """
    return JSONResponse(
        status_code=500,
        content={"error": {"message": message, "type": "server_error", "code": None}},
    )


def _search_args(tool: dict, query: str) -> dict:
    """
    search_documents tool_call 인자 생성 (routed 모드면 tool description의 첫 번째 컬렉션 선택)

    Parameters:
        tool(dict): 요청의 search_documents function 정의
        query(str): 이번 턴 사용자 질의

    Returns:
        args(dict): tool_call arguments (`query`, routed면 `collection_name` 포함)
    """
    args = {"query": query}
    if "collection_name" in tool["parameters"].get("properties", {}):
        m = re.search(r"^- ([^:\n]+):", tool.get("description", ""), re.MULTILINE)
        args["collection_name"] = m.group(1).strip() if m else ""
    return args


def _tool_call_deltas(args: dict) -> list[dict]:
    """
    search_documents tool_call 스트리밍 delta 목록 생성 (이름 chunk → 인자 chunk)

    Parameters:
        args(dict): tool_call arguments

    Returns:
        deltas(list[dict]): OpenAI chat.completion.chunk delta 목록
    """
    return [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "index": 0,
                    "id": f"call_{uuid.uuid4().hex[:24]}",
                    "type": "function",
                    "function": {"name": RETRIEVAL_TOOL, "arguments": ""},
                }
            ],
        },
        {"tool_calls": [{"index": 0, "function": {"arguments": json.dumps(args)}}]},
    ]


def _answer_deltas() -> list[dict]:
    """
    고정 답변을 ANSWER_DELTA_COUNT 조각으로 나눈 스트리밍 delta 목록 생성 (첫 조각에 role 포함)

    Returns:
        deltas(list[dict]): OpenAI chat.completion.chunk delta 목록
    """
    size = -(-len(ANSWER) // ANSWER_DELTA_COUNT)
    pieces = [ANSWER[i : i + size] for i in range(0, len(ANSWER), size)]
    return [{"role": "assistant", "content": pieces[0]}] + [
        {"content": p} for p in pieces[1:]
    ]


def _message(deltas: list[dict]) -> dict:
    """
    스트리밍 delta 목록을 비스트리밍 assistant 메시지로 합침

    Parameters:
        deltas(list[dict]): delta 목록

    Returns:
        message(dict): assistant 메시지
    """
    first = deltas[0]
    if "tool_calls" in first:
        call = {k: v for k, v in first["tool_calls"][0].items() if k != "index"}
        call["function"] = {
            "name": RETRIEVAL_TOOL,
            "arguments": deltas[1]["tool_calls"][0]["function"]["arguments"],
        }
        return {"role": "assistant", "content": None, "tool_calls": [call]}
    return {"role": "assistant", "content": "".join(d["content"] for d in deltas)}


async def _sse(
    base: dict, deltas: list[dict], finish_reason: str, usage: dict, cut: bool
) -> AsyncIterator[str]:
    """
    chat.completion.chunk SSE 스트림 생성 (delta들 → finish_reason chunk → usage chunk → [DONE])

    Parameters:
        base(dict): chunk 공통 필드 (id, object, created, model)
        deltas(list[dict]): delta 목록
        finish_reason(str): 마지막 chunk의 finish_reason
        usage(dict): 토큰 사용량
        cut(bool): True면 delta STREAM_CUT_AFTER_DELTAS개 후 연결을 끊음

    Returns:
        AsyncIterator[str]: SSE `data:` 줄
    """
    for i, delta in enumerate(deltas):
        if cut and i == STREAM_CUT_AFTER_DELTAS:
            # 예외로 끝내야 uvicorn이 chunked 종료 없이 연결을 끊는다 (정상 종료 아님)
            raise ConnectionAbortedError("e2e stream-cut")
        choice = {"index": 0, "delta": delta, "finish_reason": None, "logprobs": None}
        yield f"data: {json.dumps({**base, 'choices': [choice]}, ensure_ascii=False)}\n\n"
    last = {"index": 0, "delta": {}, "finish_reason": finish_reason, "logprobs": None}
    yield f"data: {json.dumps({**base, 'choices': [last]})}\n\n"
    yield f"data: {json.dumps({**base, 'choices': [], 'usage': usage})}\n\n"
    yield "data: [DONE]\n\n"


@app.post("/v1/chat/completions", response_model=None)
async def chat_completions(req: Request) -> dict | JSONResponse | StreamingResponse:
    """
    chat completion 응답 생성 (tool 결과가 없으면 search_documents tool_call, 있으면 고정 답변, 마커별 실패)

    Parameters:
        req(Request): OpenAI chat completions 요청

    Returns:
        completion(dict | JSONResponse | StreamingResponse): chat.completion, SSE 스트림, 또는 500 응답
    """
    body = await req.json()
    messages = body["messages"]
    tools = {t["function"]["name"]: t["function"] for t in body.get("tools", [])}
    user_text = next(
        (_text(m.get("content")) for m in reversed(messages) if m["role"] == "user"),
        "",
    )
    if MARKER_LLM_500 in user_text:
        return _server_error("e2e forced failure")

    already_searched = any(m["role"] == "tool" for m in messages)
    if not already_searched and RETRIEVAL_TOOL in tools:
        deltas = _tool_call_deltas(_search_args(tools[RETRIEVAL_TOOL], user_text))
        finish_reason, completion_tokens = "tool_calls", 20
    else:
        deltas = _answer_deltas()
        finish_reason, completion_tokens = "stop", 150
        if MARKER_SLOW in user_text:
            await asyncio.sleep(SLOW_MS / 1000)

    await asyncio.sleep(LATENCY_MS / 1000)
    # ponytail: 토큰 수는 chars/4 근사. 정확한 값이 필요하면 tiktoken으로 교체
    prompt_tokens = len(json.dumps(messages, ensure_ascii=False)) // 4
    usage = {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
    }
    base = {
        "id": f"chatcmpl-{uuid.uuid4().hex}",
        "created": int(time.time()),
        "model": body["model"],
    }
    if body.get("stream"):
        cut = finish_reason == "stop" and MARKER_STREAM_CUT in user_text
        return StreamingResponse(
            _sse(
                {**base, "object": "chat.completion.chunk"},
                deltas,
                finish_reason,
                usage,
                cut,
            ),
            media_type="text/event-stream",
        )
    choice = {
        "index": 0,
        "message": _message(deltas),
        "finish_reason": finish_reason,
        "logprobs": None,
    }
    return {**base, "object": "chat.completion", "choices": [choice], "usage": usage}


@app.post("/v1/embeddings", response_model=None)
async def embeddings(req: Request) -> dict | JSONResponse:
    """
    모델 차원에 맞춘 결정적 임베딩 응답 생성 (같은 입력 → 같은 벡터, [e2e:embed-fail]이면 500)

    Parameters:
        req(Request): OpenAI embeddings 요청

    Returns:
        embeddings(dict | JSONResponse): OpenAI embedding list 형식 응답 또는 500 응답
    """
    body = await req.json()
    inputs = body["input"] if isinstance(body["input"], list) else [body["input"]]
    if any(MARKER_EMBED_FAIL in str(text) for text in inputs):
        return _server_error("e2e forced embedding failure")
    dim = EMBED_DIMS.get(body["model"], 1536)
    data = []
    for i, text in enumerate(inputs):
        rng = random.Random(str(text))
        vector = [rng.uniform(-1, 1) for _ in range(dim)]
        data.append({"object": "embedding", "index": i, "embedding": vector})
    return {
        "object": "list",
        "model": body["model"],
        "data": data,
        "usage": {"prompt_tokens": 8 * len(inputs), "total_tokens": 8 * len(inputs)},
    }


if __name__ == "__main__":
    uvicorn.run(app, port=int(os.getenv("MOCK_PORT", "9100")), log_level="warning")
