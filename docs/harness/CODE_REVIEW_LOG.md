# Code Review Log

> Owners: `backend-code-reviewer`, `frontend-code-reviewer` · append-only (new reviews go at the end).
> Problems not fixed right away also go in [KNOWN_ISSUES.md](KNOWN_ISSUES.md). The verdict goes in your report; `pm` moves the [TASK_BOARD.md](TASK_BOARD.md) row ([HANDOFF_PROTOCOL.md §2](HANDOFF_PROTOCOL.md#2-document-ownership-matrix)).

## Format

```markdown
### CR-xxx · YYYY-MM-DD · <reviewer> · <Task ID>
- Reviewed: branch / commit range / files
- Verdict: PASS | PASS_WITH_NOTES | CHANGES_REQUESTED
- Verification: commands run and results (e.g. `uv run pytest` → 120 passed, `npm run build` OK)

| # | Severity | Location (file:line) | Problem | Requested fix | Confidence | Handling |
|---|---|---|---|---|---|---|
| 1 | Critical/Major/Minor | | | | confirmed/plausible | fixed (CR-yyy) / KI-xxx / open |

- Re-review: (CR id of the re-review after the fix)
```

## Review records

### CR-009 · 2026-11-14 · backend-code-reviewer · T-022 (reviews T-020, non-root containers + compose split)
- Reviewed: `backend/app/WorkerImage.Dockerfile`, `service-docker-compose.yaml`, `system-docker-compose.yaml`, `frontend/Dockerfile`, `nginx.conf`, `.dockerignore`, `backend/app/.dockerignore`
- Verdict: PASS_WITH_NOTES
- Verification: static review only (Docker daemon down; no image build or start). The rendered config was not printed.

Checked and fine:
- alembic: `script_location=%(here)s/migrations`, cwd=/app. env.py only uses `fileConfig` (logging), no file writes. `post_write_hooks` (ruff) run only when generating a revision. Read-only for uid 10001 is enough.
- Runtime writes: logging is a StreamHandler (no files); no open/tempfile writes in app code. Only the fastembed cache `FASTEMBED_CACHE_PATH=/cache/fastembed` (chowned in the image; a new named volume keeps ownership via copy-up). fastembed uses this path for the HF cache too, and HOME exists (/home/app, `useradd --create-home`), so secondary caches are writable.
- `.venv` interpreter: a symlink to the uv image's system python (/usr/local), runnable by non-root (static judgment; confirm with a build).
- Env vars: POSTGRES_HOST/REDIS_HOST/QDRANT_URL/KAFKA_BOOTSTRAP_SERVERS (absent from .env, so the default localhost:9092), which would be localhost in the container, are all overridden via `environment` (compose `environment` beats `env_file`). kafka:29092 matches the INTERNAL listener. POSTGRES_PORT/REDIS_PORT in .env are the default ports, so fine.
- Cross-project `depends_on`: none (only frontend→api within the same project). If infra is down, alembic/worker fail and `restart: unless-stopped` retries. Acceptable.
- alembic && uvicorn: one replica, so no race. Scaling out would bring concurrent migrations (N/A now).
- ingest-worker exists only in the service file, removed from system. No duplication.
- `.dockerignore`: the build context is `./backend/app` and `backend/app/.dockerignore` excludes `.env`/`*.env`/`.venv`/`__pycache__`. The frontend also excludes `.env*`. Secrets are injected only at runtime via `env_file`.
- OAuth: GOOGLE_REDIRECT_URI=localhost:8000 with port 8000:8000 published + FRONTEND_URL=localhost:5173 (5173:8080), so the flow holds. CORS allow_origins is the same origin.
- `/metrics`: nginx proxies only `/api/`, so it isn't exposed on 5173. Reachable from the host via the 8000:8000 publish (intended, since Prometheus scrapes host.docker.internal:8000; same as before).

| # | Severity | Location | Problem | Fix | Confidence | Handling |
|---|---|---|---|---|---|---|
| 1 | Minor | `WorkerImage.Dockerfile:3-4` | The comment says bytecode is precompiled at build time, but `pyproject.toml` has no build-system, so the project isn't installed. `UV_COMPILE_BYTECODE` compiles only site-packages, not the /app sources (.py). At runtime /app is root-owned, so `__pycache__` can't be written (silently skipped). Only adds app-source compile cost (hundreds of ms to seconds) per start; no functional impact | Fix the comment, or add `RUN python -m compileall -q /app --exclude '\.venv'` after `COPY . .` | confirmed (from code) | open |
| 2 | Minor | `service-docker-compose.yaml` api | No api healthcheck. frontend `depends_on: api` guarantees start order only (small impact since nginx resolves DNS at runtime) | Optional: add a `/health` healthcheck | plausible | accepted |
| 3 | Minor | `WorkerImage.Dockerfile:20` | Numeric uid in `USER 10001` is correct. But if `/cache/fastembed` weren't created in the image, a bind mount would be root-owned, so keep the named volume (OK today) | No action | confirmed | accepted |

Not reviewed: image build, real uid 10001 start/migration, nginx -t, model download writes. Suggested smoke after the daemon is back: `docker compose -f service-docker-compose.yaml up -d --build`, then `docker exec api id`, `docker logs api` (alembic passes), `curl localhost:8000/health`, `curl -o /dev/null -w '%{http_code}' localhost:5173/metrics` (SPA index 200 or 404, not metrics).
- Re-review: not needed

### CR-010 · 2026-11-14 · backend-code-reviewer · T-024 (T-020 revision: project name + compileall)
- Reviewed: `system-docker-compose.yaml:4`, `service-docker-compose.yaml:56`, `monitoring-docker-compose.yaml:125`, `backend/app/WorkerImage.Dockerfile` (compileall added)
- Verdict: PASS_WITH_NOTES
- Verification: static review and grep only (Docker daemon down; no image build). The rendered config was not printed.

Checked and fine:
- Network name: system `name: rag_chatbot_system` → default network `rag_chatbot_system_default`. The external names at service:56 and monitoring:125 and the header comments all match.
- compileall ownership/permissions: runs as root before `USER 10001`; default umask 022 makes the pyc files root-owned 644, readable by non-root. No runtime writes needed.
- Interpreter: `ENV PATH` is set after this RUN, so `python` is the system python3.13 (uv image), and the venv uses the same interpreter, so the pyc magic number matches. Source mtimes are recorded in the pyc and COPY preserves mtimes, so no invalidation.
- `.venv` recompile: pyc files already built by `UV_COMPILE_BYTECODE` have current mtimes, so compileall skips them. Negligible time/size impact.

| # | Severity | Location | Problem | Fix | Confidence | Handling |
|---|---|---|---|---|---|---|
| 1 | Minor | `WorkerImage.Dockerfile:14` | compileall also walks the `.venv` site-packages. Some packages may ship deliberate syntax-error files (test data etc.); then the exit code is 1 even with `-q` and the build can break. uv's own compile ignores per-file failures | `python -m compileall -q -x '/\.venv/' /app` (app code only, also removes the duplicate walk) | plausible (build not confirmed) | open; apply if the build fails |

Not reviewed: real image build (#1 needs confirming), whether `__pycache__` is used after start. Re-review: not needed.

### CR-016 re-review addendum (T-043 revision)

Verdict: PASS_WITH_NOTES. Traced by code read only; build/lint by PM (OK), no browser pass.
- F1 fixed: `ChatPage.tsx:93-101` focuses the close button and adds a document Escape listener (cleanup on close); `closeList` (`:104`) restores focus to the Chats button, used by Escape, ✕, select (`:236`), New chat (`startNewChat`) and delete-active (`onActiveDeleted={onNewChat}`, `ChatListPanel.tsx:47`); `role=dialog`/`aria-modal`/`aria-label` only while open (`:216-218`); main column `inert={listOpen}` (`:240`). `closeList` reads only refs and a setter, so the effect's closure is not stale.
- F2 fixed: `useChat.ts:44-51` reads the active id from a ref at success time; deleting A then opening B no longer resets B.
- F3 fixed: explicit return types at `useChat.ts:31,39`.
- Known edge (open overlay below lg, widen past lg): confirmed by trace. Main stays `inert` and the aside keeps `role=dialog`, so the composer is unreachable until Escape, selecting a chat, or New chat. Not blocking: lg+ viewport change mid-overlay is rare, three exits exist, nothing is lost. Minor (tablet rotation is the realistic trigger). Cheapest fix if wanted: an effect that listens to `matchMedia('(min-width: 1024px)')` `change` and calls `closeList()`, or `inert={listOpen && !isLg}`.

## CR-017 — T-042 chat list + delete (uncommitted backend diff, feat/chat-session)

Verdict: PASS_WITH_NOTES. Read by code only; no live Postgres (docker down), so the SQL was not run through EXPLAIN. pytest/ruff by PM (151 passed), not re-run.

| # | Sev | Where | Finding | Fix | Conf. |
|---|-----|-------|---------|-----|-------|
| F1 | minor | `agent_orchestrator.py:~196-218` vs `send_message` | Ownership is checked before the lock, never re-checked after it. A send that passed `_get_owned_chat` just before a delete finished acquires the freed lock, runs the whole LLM turn, then the persist step hits the FK on the deleted chat (500) and recreates an orphan checkpoint thread. Window is one Redis round trip, and the user is deleting a chat they are chatting in. A second delete of a gone chat returns 204 instead of 404 (idempotent, fine). | Re-fetch the chat after the lock in both paths (cheap), or catch the FK error in persist and clear the thread | plausible |
| F2 | minor | `agent_orchestrator.py:~215` | `delete_chat` keeps the read transaction from `_get_owned_chat` open (no `db.commit()` as `send_message` does) while awaiting Redis and `adelete_thread`. Short I/O, so only a brief idle-in-transaction connection; the repo `commit()` ends it. | Optional `await db.commit()` after the ownership check, for consistency | confirmed |
| F3 | minor | `chat_repository.py:~152` | Title subquery is a select-list scalar subquery. With `LIMIT 100` and a sort on another expression Postgres usually postpones it, but it can run once per owned chat. Index `ix_chat_messages_chat_id_created_at` serves the ordered scan (role filtered on heap, `id` tiebreak needs an incremental sort over the few rows per chat). Fine at current scale; check EXPLAIN once a DB is up. | None now | plausible |

Verified OK:
- SQL: `max()` with no GROUP BY in a LATERAL always yields one row, so `JOIN LATERAL ... ON true` keeps chats without messages (NULL last_message_at; `coalesce(..., created_at)` handles it). Owner filter and `id` tiebreak are deterministic. `regexp_replace(..., 'g')`, `btrim`, `left(text, 61)` are valid Postgres. Max-61 chars is cut in SQL and the ellipsis is added in `_truncate_title`, so the boundary is exact (60 fits, 61 gets the ellipsis). One statement, no N+1. `ChatMessageRole.USER.value` matches the stored string role.
- Delete: ownership then lock (409 before any destructive step), checkpoint thread first, row second; a failure between them leaves the row, so the same request retries cleanly. Lock released in `finally` on every path after acquire; a cancellation hits the same `finally` as `send_message` (the one `await redis.delete` runs once). CASCADE on `chat_messages.chat_id` confirmed in `models/chat.py:48`. `adelete_thread` exists in langgraph-checkpoint-postgres >= 3.2.1.
- `send_message` refactor: same order (owner check, commit, acquire, try/finally release), same 409 message and `code_path` (`agent_chat_orchestrator-send_message-error`); only the warning log gained `action`. Unchanged.
- Layering, Korean docstrings, logs only in the service layer, no f-string logs: OK. `chat_model` etc. map by name through `from_attributes` on the dataclass, OK. The import order in the orchestrator constants block is off (`CHAT_LIST_LIMIT` after `CHAT_SUMMARY_MODEL`); ruff passed, so a nit only.
- Orphan `chat_usage_logs` / `agent_tool_call_logs` rows: acceptable for now. They are aggregate/audit data, carry only a chat id string, and the API docstring says so. Revisit if a privacy/erasure requirement shows up (they hold no message text).

Test gaps: repository tests assert on compiled statements and mocks, so they do not prove the SQL runs on Postgres (types, `lateral`, `left` binding). Add one integration check against a real Postgres when docker is up (chat with messages, without messages, 2 user messages, long and multi-space title, ordering). No test for the delete-vs-send race (F1) or for cancellation during delete. The delete tests use `InMemorySaver`, not `AsyncPostgresSaver`.
Not reviewed: frontend, Alembic (no migration in the diff), real checkpoint tables.

### CR-017 re-review addendum (T-042 revision)

Verdict: PASS. Code read only; pytest 154 / ruff by PM, not re-run by me.
- F1 closed: both `delete_chat` (`agent_orchestrator.py:221`) and `send_message` (`:255`) re-run `_get_owned_chat` after the lock, so a send that wins the lock after a delete finished gets 404 before `_run_turn`; the stale-`chat` risk is gone because `_run_turn` (`:257`) receives the re-fetched object. Delete-vs-delete returns 404 on the loser. The lock is held by one request through delete, so no check-then-act gap remains.
- F2 closed: `db.commit()` at `:216` (delete) ends the read transaction before Redis and `adelete_thread`; a second commit at `:222` / `:256` does the same after the re-check, and the re-check's own 404 raises before it.
- Lock: every post-acquire path (re-check 404/403, adelete_thread or delete error, `_run_turn` error, cancellation) is inside `try/finally` and releases once; a 409 raises in `_acquire_turn_lock` before `try`, so a lock held by someone else is never deleted. `send_message` keeps the 409, rollback and persist behavior (`_run_turn` unchanged).
- Tests: the two `after_lock` tests assert 404, no agent / no thread or row delete, lock released; the ordering test proves commit precedes lock and `adelete_thread`. Minor gap: no assertion that `_run_turn` gets the second `chat` (both stubs return equal objects), not blocking.

## CR-018 — T-044 Markdown rendering of assistant messages (uncommitted, feat/apply-markdown-on-chat-page)

Verdict: PASS_WITH_NOTES. Code read only; build/lint by PM (OK), no browser pass, no test runner exists.

| # | Sev | Where | Finding | Fix | Conf. |
|---|-----|-------|---------|-----|-------|
| F1 | minor | `Markdown.tsx:11-49`, `MessageBubble.tsx:18` | A long unbroken token (URL, hash, path) in a paragraph/list/heading has no wrap rule, so it can overflow the bubble now that the wrapper has `min-w-0`. Same as before for plain text, so not a regression. | `break-words` on the assistant bubble div | plausible |
| F2 | minor | `Markdown.tsx:12-15,23` | Heading/list/blockquote nodes drop react-markdown's `node` prop correctly, but `ol` loses `start` and `li` task-list checkboxes (GFM) use defaults; a list starting at 3 renders from 1. Only matters if the LLM emits split lists. | Pass `start` through on `ol` if seen in practice | plausible |
| F3 | nit | `Markdown.tsx:35` | Inline `code` styling is also applied to fenced code; the `pre [&>code]` overrides neutralise it. Works (arbitrary-variant selector outranks the utilities), just indirect. | None | confirmed |

Verified OK:
- Security: no `rehype-raw`, no `dangerouslySetInnerHTML`, default `urlTransform` kept (raw HTML is escaped as text). `a` goes through `safeHttpUrl` (http/https only; `javascript:`/relative/invalid fall back to plain text children), `target=_blank rel="noopener noreferrer"`. Images (`![]()`) are not mapped, so default `img` renders with a urlTransform-sanitised `src`; this can trigger an external fetch of an LLM-chosen URL (tracking-pixel class). Accepted unless you want `img: () => null`.
- Rules: no `any`, named export only, props `interface`, explicit return type, `components` at module scope (stable identity, no remounts), `remarkPlugins` array is an inline literal but react-markdown handles it cheaply.
- Styling: Tailwind only; every token used (`surface-2/3`, `line`, `line-strong`, `fg`, `muted`, `soft`) exists in `index.css @theme`. No green/brand colour used, so D-015 holds.
- Overflow: `pre` and the table wrapper scroll inside the bubble (`overflow-x-auto`, `w-max min-w-full`). `min-w-0` on the wrapper in a flex row only lets it shrink; for user bubbles the width is still content-sized up to `max-w-2xl`, so it is harmless.
- User messages unchanged (`whitespace-pre-wrap` kept, plain string child).
- Bundle 489 kB / 148.7 kB gzip: acceptable, chat is the main route.

## CR-019 — T-048 SSE chat streaming (uncommitted frontend diff, feat/chat-stream)

Verdict: PASS_WITH_NOTES. No blocking findings. `npm run build` OK (109 modules, JS 323 kB / 98.7 kB gzip), `npm run lint` clean (both re-run by me). No browser or screen-reader pass; everything below is traced from code, except the parser, which I ran.

| # | Sev | Where | Finding | Fix | Conf. |
|---|-----|-------|---------|-----|-------|
| F1 | minor | `useChat.ts:140-153` vs cache write `:205-217`; `ChatPage.tsx:73-82,192` | On `done` the optimistic bubbles (`turn.id`, `${turn.id}-answer`) are replaced by cache messages with `chatMessageId(...)` ids. Keys change, so both bubbles unmount/remount (text selection lost, possible flicker), and `lastMessageId` changes, so the log scrolls smoothly to the START of the answer (`block: 'start'`). A user who was reading the end of a long streamed answer is jumped back up at the moment it completes. Streaming itself never follows the tail (id is stable during the stream). | Give the optimistic user/answer messages the same ids the cache write will use (`chatMessageId(id, n)` / `n+1`, n = history length), so keys survive; the scroll effect then does not fire on done. | confirmed by trace |
| F2 | minor | `useChat.ts:198-204`, `MessageBubble` | Each delta calls `setTurn`, which re-renders `ChatPage` and rebuilds `messages`; every `MessageBubble` (not memoized, citations included) re-renders per token. Cost is plain text, so cheap for ~50 messages. It grows with chat length and token rate. | `export const MessageBubble = memo(...)` (history messages are stable refs from the cache, so it works), or coalesce deltas per animation frame. Measure first; not urgent. | plausible |
| F3 | minor | `ChatPage.tsx:311-316` | `aria-busy` on a `role=log` is honored inconsistently: several screen reader/browser pairs ignore it and announce every text growth (token chatter). Where honored, it works: the question and the pre-token ThinkingIndicator are announced normally, busy is set from the first token and cleared on done, and the finished answer is a remounted node (F1), so it is announced once. | Keep. For robustness, put `aria-live="off"` / `aria-hidden` on the in-flight bubble and announce the final answer via the existing log, or test with VoiceOver and NVDA once. | plausible |
| F4 | minor | `frontend/nginx.conf:19` | `proxy_buffering off` is location-wide. It does not affect uploads (request side is `proxy_request_buffering`, untouched, and `client_max_body_size` is separate). It does change every `/api/` response from buffered to pass-through, so a slow client holds an upstream connection for the whole body. Negligible for the small JSON responses here. The backend already sends `X-Accel-Buffering: no` (D-018a), which turns buffering off per response, so the global directive adds nothing. | Drop the directive and rely on the header (smaller blast radius), or keep it as defense in depth knowingly. | confirmed |
| F5 | nit | `chat.ts:88,90` | Stream `error` and truncated-stream failures are `ApiError(200, ...)`. `turnErrorText` maps status 200 to the generic "Couldn't get an answer" copy, which is right (no raw `detail`, KI-058), but a 200-status error is misleading if anyone later branches on `status`. A malformed frame throws `SyntaxError`, which takes the same generic path. | Optional: use status 0 or a dedicated `StreamError`. | confirmed |

Verified OK:
- Parser (`sse.ts`), run by me with a scratch script outside the repo against the real file: a stream with CRLF, multi-byte Korean text and multi-line `data:` was split at EVERY byte offset (including inside `\r\n`, inside `\r\n\r\n`, inside a UTF-8 sequence): 0 mismatches against the unsplit result. Multi-line data joins with `\n`. A trailing frame with no blank line is dropped (spec behavior; `streamMessage` then throws the "ended before complete" error, matching D-018). `: ping` comment frames and unknown events are skipped. Empty `data:` yields `''` and `JSON.parse` fails into the generic error path.
- Abort and cleanup: `controller.abort()` rejects the pending `reader.read()`, the generator's `finally` cancels the reader, and `run`'s catch returns on `signal.aborted` (no error flash). Early `return` on `done`/`error` runs the same `finally`, closing the connection. The backend persists BEFORE emitting `done` (D-018b), so cancelling right after `done` cannot lose the turn. After an abort, the loop could process at most frames already buffered, and `onToken` is guarded by `t?.id === next.id`, so a late delta cannot land on another turn (retry only runs after the previous stream ended).
- Unmount or navigating away mid-stream: the turn keeps running by existing design (unchanged from the non-streaming version). Tokens then call `setTurn` on an unmounted hook, which is a harmless no-op in React 19, and `done` writes only into a still-cached chat. Switching chats shows no foreign tokens (`visibleTurn` filters by chatId). Sending in another chat aborts the first stream via `abortInflight`; as before, only the answer is lost, and it is all-or-nothing.
- Streaming text vs cache write on `done`: the answer from `done` is authoritative (`toAnswer(done)`), and the streamed text is discarded, not merged. The cache write and `setTurn(null)` run in the same tick, so no duplicate and no missing bubble was found by trace (the query result updates synchronously; only observer notification is batched). Error after partial tokens: `answer` is cleared and the question is kept for Retry; `retry` spreads a turn with `answer: ''`.
- Types: `StreamTokenEvent`, `StreamErrorEvent`, and `ChatMessageResponse` match D-018. `JSON.parse(...) as` casts sit at the trust boundary (backend-owned contract), acceptable; no `any`, no default export, no raw `fetch` in components (`apiResponse` in `lib/api`). `apiFetch` behavior is unchanged by the refactor. Pre-stream non-2xx stays JSON `ApiError`, so 401/409/403/404 handling is intact.
- Not blocking and not in scope: no automated parser test exists (no runner in `frontend/`); the check above lives only in my scratch dir. Worth adding once a runner (vitest) is approved.

Not reviewed: live backend stream and nginx behavior (docker not run), screen readers, long-chat render profiling.

### CR-019 re-review (T-049): F1 and F4 fixes from T-048

Verdict: PASS. No blocking findings. `npm run build` OK (JS 323.50 kB / 98.71 kB gzip) and `npm run lint` clean, both re-run by me. Traced from code only; no browser pass.

- F1 resolved (`useChat.ts:139-160`). The in-flight question and answer get `chatMessageId(chatId, n)` and `n+1`, with n = history length. These are the ids the cache write on done produces (`:217,:224`), so the keys survive and `lastMessageId` is unchanged on done.
  - No duplicate keys: the in-flight ids are always at or above the history length, and the cache write appends at the same n. `staleTime: Infinity` means no refetch lands mid-turn. `abortInflight` only invalidates with `refetchType: 'none'`.
  - Failed turn plus Retry: the question stays at `msgId(0)` (the answer bubble is dropped when `answer` resets to ''). Retry spreads the same turn, so the id is stable and no answer bubble shows until the first token.
  - Brand-new chat: ids are `${turn.id}-0` until createChat returns. They then switch to `chatMessageId(id, 0)` once, because the cache is seeded with `messages: []`. This is before any token arrives, so the only effect is one remount of the user bubble. Accepted, cosmetic.
  - Residual, minor and not new: if a refetch landed between the server persisting and `done`, the cache write would append to the already-refetched history. This needs a forced refetch, which `staleTime: Infinity` rules out. No action.
- F4 resolved (`nginx.conf:17`). `proxy_buffering off` is gone and a comment now points to the backend `X-Accel-Buffering: no` header (D-018a). The live stream through nginx was not run (docker not run), so one manual check remains: tokens should arrive incrementally via the frontend container.

## CR-020 — T-047 SSE chat streaming backend (uncommitted `git diff -- backend`, feat/chat-stream)

Verdict: CHANGES_REQUIRED (1 blocking). PM's run was not repeated (pytest 175 passed, ruff clean). I ran two scratch repros outside the repo against the real Starlette 1.3.0 / anyio 4.13.0 / uvicorn 0.49.0 in `backend/app/.venv`.

| # | Sev | Where | Finding | Fix | Conf. |
|---|-----|-------|---------|-----|-------|
| F1 | major (blocking) | `agent_orchestrator.py:_stream_turn` finally (`redis.delete`), `_abort_stream`/`_shielded`; `chats.py:_sse_frames` | **The cleanup never runs when the client disconnects while the agent is working (the common case).** uvicorn advertises `spec_version` "2.3" (`h11_impl.py:206`, `httptools_impl.py:227`), so `StreamingResponse.__call__` takes the `create_collapsing_task_group` (anyio) branch and cancels `stream_response` via a cancel scope on `http.disconnect`. anyio cancellation is level-triggered: every later suspending `await` in that task raises `CancelledError` again. The `except BaseException` path calls `_shielded(...)`, whose `except CancelledError: await task` gets re-cancelled, and awaiting a task directly cancels it, so the rollback task is killed. Then `await self._redis.delete(lock_key)` in the finally is cancelled too. Repro with the real `StreamingResponse` (spec 2.3) and the repo's `_shielded`: disconnect after the first chunk leaves the log empty (neither rollback nor lock delete completed). Effects in prod: (a) lock stays until TTL 300s, so a retry or resend in the same chat gets 409 for up to 5 min (the frontend aborts the stream on chat switch/new send, `useChat.ts:161`); (b) the thread is not restored, which is the CR-012 F1 case (dangling tool_calls make the next turn fail at the provider) once the lock expires; (c) the graph stream close in `_abort_stream` is also skipped. Plain-asyncio cancel (what the tests and `ainvoke` path use) is edge-triggered and works, which is why it was missed. | Run all cleanup under an anyio shield: `with anyio.CancelScope(shield=True): await stream.aclose(); await self._rollback_thread(...)` in `_abort_stream`, and the same around `redis.delete` in `_stream_turn`'s finally. anyio is already installed (Starlette dep). Verified: the same repro with `CancelScope(shield=True)` around the rollback and the delete gives `['rollback done', 'lock deleted']`. Keep `_shielded` or drop it in favor of the scope; it is not sufficient alone. | confirmed (repro) |
| F2 | minor (test gap, blocking with F1) | `tests/api/v1/endpoints/test_chats.py:443` `test_stream_message_failed_with_client_disconnect` | The test does go through the real app/middleware and the anyio task-group path (no `spec_version` in scope defaults to "2.0"), but the fake stream's `finally` only does `closed.set()` (sync). Nothing awaits in cleanup, so F1 cannot show. The orchestrator tests (`test_agent_orchestrator.py:1565,1618`) cancel with plain `task.cancel()`/`aclose()`, again edge-triggered. | Make the fake stream's finally `await asyncio.sleep(0)` before `closed.set()`, or drive the real `_stream_turn` with a fake redis/graph whose delete/rollback await, under `StreamingResponse` with `spec_version` "2.3". Assert rollback ran and `redis.delete` was called. | confirmed |
| F3 | minor | `_stream_turn` / `_sse_frames` | If the disconnect lands while the generator is suspended at a `yield` (Starlette is in `await send`), Starlette does not `aclose()` the body iterator; cleanup waits for the asyncgen GC finalizer (runs in a separate task, so it is outside the cancel scope and works, but timing is non-deterministic). Not a bug on its own. | Optional: nothing, or `StreamingResponse(..., background=...)` is not helpful; accept. | plausible |
| F4 | minor | `_abort_turn` `logger.exception` | Every client disconnect (Cancelled/GeneratorExit) is logged at ERROR with a traceback as "메시지 처리 실패". Pre-existing pattern for non-stream cancel, but disconnects are now routine. | Log `CancelledError/GeneratorExit` at `info`/`warning` without traceback. | confirmed |

Judgment on the developer's deviations:
1. Per-await deadline: OK. `deadline` is absolute (`loop.time() + 240`), so time spent suspended at a `yield` (slow client) counts against the next await. Graph activity ends by 240s. Remaining unbounded parts are `_finish_turn` (DB, prune) and cleanup, the same as the non-stream path; they must fit in the 60s slack to the 300s TTL. The lock cannot expire under a running graph.
2. Close graph stream, then rollback: the order is right (aclose before `aupdate_state`). It does not take effect on the disconnect path until F1 is fixed.
3. Usage-log failure after `add_turn_messages`: not made worse. `_finish_turn` has the same sequence as the old `_run_turn`; the stream only adds an `error` event after the tokens were shown, and a client retry duplicates the saved turn exactly as in non-stream KI-044. Keep KI-044 OPEN.

Verified OK:
- Non-stream behavior unchanged: `send_message` still `_run_turn` under `asyncio.timeout(240)`, same log/rollback, endpoint returns `_to_message_response` (same fields). `stream_usage=True` only affects streaming calls, so the loadtest mock (rejects stream=true) is not hit by the non-stream path.
- Pre-stream errors: `_lock_owned_chat` runs before the `StreamingResponse` is created, so 401/403/404/409/422 are JSON; the lock is deleted on any failure there (`except BaseException`).
- DB session: FastAPI 0.136.3 keeps the yield dependency open until the response ends. `_lock_owned_chat` commits before the LLM loop, so no connection is held while streaming; the session is used only in `_finish_turn`.
- Exactly one of done/error: done is in `else` (after persistence), errors in except branches; AppException message vs generic message is correct; `BaseException` re-raises without yielding.
- Layering and conventions: logs only in the service layer; endpoint has no logging; Korean docstrings/comments; `GENERIC_ERROR_MESSAGE` shared with the handler; `_answer_token` limits to `langgraph_node == "model"`.
- Accepted per D-018c: lock left until TTL if the client drops before the generator's first iteration.

Not reviewed: live Redis/Postgres/Qdrant/OpenAI stream, nginx pass-through, load behavior (many concurrent streams x 240s). Coverage gaps: F2, plus no test for the deadline firing mid-stream with a real clock (fake only), and none for disconnect during `_finish_turn`.

### CR-020 re-review (T-047 / T-046 revision, uncommitted, feat/chat-stream)

Verdict: PASS_WITH_NOTES. F1 and F2 are resolved. F4 is done. No blocking items.

Checks run (dummy env, from `backend/app`):
- My CR-020 repro `starlette_fix.py` (real `StreamingResponse`, spec_version 2.3, and the repo's `_shielded`) now prints `['rollback done', 'lock deleted']`. Before the fix the log was empty.
- `PYTHONPATH=. uv run pytest -q`: 176 passed. (Plain `uv run pytest` fails collection with ModuleNotFoundError in my shell; I did not look into why. `PYTHONPATH=.` works.)
- Negative check: I temporarily replaced `with anyio.CancelScope(shield=True):` in `_shielded` with `if True:`. This gave 2 failed, 174 passed: `test_stream_message_failed_with_client_disconnect` and `test_stream_message_failed_with_anyio_cancel_scope_after_first_token`. So both new tests fail without the fix. The file was restored (`cp` back; the diff stat is unchanged).
- Scratch `hang2.py`:
  - Non-streaming asyncio `task.cancel()`: `_shielded` runs the inner task to completion, then raises CancelledError. This is the same behavior as before.
  - An outer `anyio.move_on_after` scope: the shielded call finishes, then the scope cancels (`cancel_called=True`). No hang.

Notes (non-blocking):
- N1, shutdown risk. The shield makes the cleanup uncancellable (Redis delete, `aclose`, rollback), so a hung Redis or DB call in the cleanup can delay shutdown or disconnect handling. This is bounded by the redis-py and DB socket timeouts. That is not worse than before, because the old code also awaited the task. Confirm the Redis client has `socket_timeout`; I did not check.
- N2, anyio dependency. `anyio` is locked at 4.13.0 (`uv.lock`) and is a hard dependency of starlette, fastapi, httpx and openai, so the import cannot go missing. It is absent from `pyproject.toml`. `uv add anyio` is not required to merge. It is a cheap one-liner that makes the direct import honest, so do it if you want, as a follow-up.
- N3, the F3 note stands. A disconnect while the generator is suspended at a `yield` relies on the asyncgen finalizer. This is accepted.

Not reviewed: live Redis/Postgres/OpenAI streaming and nginx pass-through.

## CR-021 · 2026-12-18 · backend-code-reviewer · T-060 (reviews T-059 e2e OpenAI mock + container setup, uncommitted, main)

Verdict: PASS_WITH_NOTES. No blocking findings.

Reviewed: `e2e/mock/mock_llm.py`, `test_mock_llm.py`, `Dockerfile`, `docker-compose.e2e.yaml`, `git diff service-docker-compose.yaml`; refs `core/model_config/chat_model_config.py`, `clients/embedding/openai_embedding_client.py`, `services/agent/agent_orchestrator.py`, `uv.lock`.

Checks run (from `backend/app`):
- `PYTHONPATH=. uv run pytest ../../e2e/mock -q` -> 12 passed.
- Real-network repro (scratch, `python -I`): mock under real `uvicorn` on :9199 with `OPENAI_BASE_URL` env and the backend's `ChatOpenAI(stream_usage=True, max_retries=2)` settings.
  - Plain `astream`: parsed 4 content deltas plus empty usage/finish chunks, 0.02s. So the SSE chunk format, role-first delta, `choices: []` usage chunk and `[DONE]` all parse in langchain.
  - `[e2e:stream-cut]`: after 2 deltas the client got `OpenAIConnectionError` (subclass of `openai.APIConnectionError`) in 0.01s. No hang, no SDK retry (mid-stream). uvicorn logs one ERROR traceback server-side (harmless).
  - `[e2e:llm-500]` via `ainvoke`: `InternalServerError` after 1.2s (SDK retries 2x, all 500). Fine.
  - `OPENAI_BASE_URL` is honoured by both `ChatOpenAI` (no `base_url` arg) and the embedding client's `AsyncOpenAI(api_key=...)`, so the override needs no backend code change.
- `docker compose config`, image build and run: not run by me (Docker daemon down); PM's `config -q` exit 0 is taken as reported. Base tag `python:3.13.18-slim-bookworm` exists (Docker Hub API returned 200).

Focus answers:
1. SSE format: OK (above). Tool-call turn uses name chunk then arguments chunk with `finish_reason: tool_calls`, which langchain assembles; verified by the 3 stream tests with `ChatOpenAI`.
2. Marker scope: OK. `user_text` is the last `role == "user"` message (`mock_llm.py:216`); `tool` messages are ignored; the orchestrator only appends one `HumanMessage(query)` per turn (`agent_orchestrator.py:98`) and history lives in the checkpointer, so a marker in an earlier turn does not re-trigger. Gap: no test asserts this (see F2).
3. Stream-cut hang: no. Shown above with real uvicorn; the ASGI exception makes uvicorn close the transport without the terminating chunk, and the client fails at once. The in-process test (`raise_app_exceptions`) alone would not prove this; my run does.
4. Dockerfile: non-root (`USER 10001`, numeric), tag pinned to a patch version, fastapi/uvicorn pinned and equal to `uv.lock` (0.136.3 / 0.49.0), app file root-owned read-only, no `EXPOSE`-only host publish (no `ports:` in override, so :9100 is reachable only on the compose network).
5. Local setup unchanged: yes when `backend/app/.env` exists (same file loaded, same order). Compose merges `env_file` lists by appending, and `environment` wins over `env_file`, so a local real `.env` cannot leak a real `OPENAI_API_KEY` into an e2e run (`sk-mock` overrides; Langfuse/Tavily blanked). One behavior change, F3.
6. Secrets: none committed or required. Only dummies (`sk-mock`, `dummy`, `dummy-e2e`). `docker.env` is gitignored and `required: false` in the override.
7. test_code.md / Korean: docstrings and comments are Korean and in the project's format; test names follow `test_*_success/failed_with_*`. Not verified line by line against every rule in `test_code.md`.

| # | Severity | Location | Problem | Fix | Conf. |
|---|---|---|---|---|---|
| F1 | Minor | `service-docker-compose.yaml:9-11` | `required: false` makes a missing `backend/app/.env` silent for every user, not only CI. A fresh local clone now starts api/ingest-worker without secrets and fails later at config validation (or runs with defaults) instead of a clear compose error. Also needs Compose >= 2.24. | Keep the base file strict and put `required: false` only in `e2e/mock/docker-compose.e2e.yaml`. Merge appends env_file lists, so instead override with `env_file: !override [ {path: docker.env, required: false} ]` (Compose >= 2.24) so the base `.env` entry is dropped in e2e. | confirmed (by reading; not run, `docker compose` merge semantics from docs/PM `config -q`) |
| F2 | Minor (test gap) | `e2e/mock/test_mock_llm.py` | No test that a marker in an earlier user message does not re-trigger (the property qa's multi-turn UI tests depend on), and the stream-cut test uses an in-process ASGI transport only. | Add one test with messages `[user "[e2e:llm-500]", assistant, user "정상"]` expecting 200, and one stream-cut case through real uvicorn (subprocess) like my scratch repro. | confirmed |
| F3 | Minor | `e2e/mock/Dockerfile:2` | Tag is pinned but not by digest, and starlette/h11/pydantic come in transitively unpinned, so a rebuild can drift from the `uv.lock` set the tests ran against. | Optional: pin `starlette` too, or add the digest in CI. | plausible |
| F4 | Minor | `e2e/mock/docker-compose.e2e.yaml:15-17` | The override relies on `docker.env` for Postgres/Redis credentials but marks it `required: false`; if CI forgets to create it, api starts with a missing DB password and fails late. | Mention in T-062 that CI must create `docker.env` (the docstring does), or add a `docker compose config` step that asserts it. | plausible |
| F5 | Nit | `mock_llm.py:230-231` | `[e2e:slow]` sleeps before response headers, not between deltas, so it simulates a slow first byte (still below `CHAT_MODEL_TIMEOUT_SECONDS=60`, no retry). Matches the stated contract ("delays the answer"); only note it in case a UI test expects partial text first. | None. | confirmed |

Not reviewed: image build and container run (daemon down), healthcheck behavior in compose, the Playwright suite, whether `docker.env` dummy generation in CI exists (T-062).
Test coverage gaps: F2; no test for `routed` collection selection beyond what the tool test covers; embeddings marker only tested with the SDK passing strings (the backend client does the same, so OK).

## CR-022 · 2026-12-18 · backend-code-reviewer · T-060 re-review (T-059 revision 2, against CR-021)

Verdict: PASS_WITH_NOTES. No blocking findings. CR-021 F1 and F2 are closed. F3 and F4 stay open by decision (F4 tracked on T-062).

Checks run:
- `git diff HEAD -- service-docker-compose.yaml`: empty (base file reverted, `.env` stays required there).
- `docker compose -f service-docker-compose.yaml -f e2e/mock/docker-compose.e2e.yaml config` (Compose v5.8.1, offline, `docker.env` and `backend/app/.env` both present locally):
  - `!override` replaces only the `env_file` list. The base `environment` block still merges: api and ingest-worker keep `KAFKA_BOOTSTRAP_SERVERS`, `QDRANT_URL`, `REDIS_HOST`, `POSTGRES_HOST`, `FASTEMBED_CACHE_PATH`, `HF_HUB_*`, and the e2e keys (`OPENAI_BASE_URL=http://mock-llm:9100/v1`, `OPENAI_API_KEY=sk-mock`, blank Langfuse/Tavily) win.
  - `docker.env` is loaded (`POSTGRES_USER`, Qdrant key present). Keys that exist only in `backend/app/.env` (`GOOGLE_REDIRECT_URI`, `REDIS_PORT`, `SESSION_*`, `QDRANT_API_KEY`, ...) are absent from the merged output, so the base `.env` entry is dropped as intended.
- `uv run pytest ../../e2e/mock -q` (from `backend/app`): 13 passed.
- F2 test (`test_mock_llm.py:291`): sends user (marker) -> assistant -> user (clean) with tools, and asserts a normal tool call with `query == "정상 질문"`. It fails if the marker were scanned across history, so it covers the CR-021 gap.

Findings:
| # | Severity | Location | Problem | Fix | Conf. |
|---|---|---|---|---|---|
| N1 | Minor | `e2e/mock/docker-compose.e2e.yaml:37-38` | `"9100:9100"` binds all host interfaces, and the mock has no auth. Nothing in this repo clashes: the monitoring compose publishes only :9090 and :3000, and `node-exporter` has no host port (its :9100 is compose-network only). A real host `node_exporter` on Linux dev boxes defaults to :9100 and would fail the bind (`port is already allocated`). Containers reach the mock by service name, so the publish is only for the host preflight. | Use `"127.0.0.1:9100:9100"`. If port clashes matter, make it `"${E2E_MOCK_PORT:-9100}:9100"` and set `E2E_MOCK_URL` to match. | confirmed (config + grep); clash is environment-dependent |
| N2 | Nit | `e2e/mock/docker-compose.e2e.yaml:6`, `mock_llm.py:31-33` | `!override` needs Compose >= 2.24, which is documented. An older Compose appends instead (or errors), so the CI image must meet it. | State the minimum in T-062's CI setup. | plausible |

Safe to publish? Yes for local and CI use; N1 is a hardening note, not a blocker.

Not reviewed: image build and container start (daemon down, per PM), healthcheck in a live run, the Playwright suite. Open from CR-021: F3 (no digest pin, transitive starlette/h11/pydantic unpinned), F4 (CI must create `docker.env`, T-062).

## CR-023 · 2026-12-18 · backend-code-reviewer · T-063 tests refactor, T-062 CI workflow, T-065 upload 404 (uncommitted, main)

Verdicts: T-063 PASS_WITH_NOTES. T-062 CHANGES_REQUIRED. T-065 PASS.

Checks run (backend/app): `uv run pytest -q` -> `245 passed, 1 warning in 19.20s`. `uv run ruff check . ../tests` -> `All checks passed!`. `uv run ruff format --check . ../tests` -> `132 files already formatted`. `cd e2e/mock && uv run --project ../../backend/app pytest -q test_mock_llm.py` -> `14 passed in 2.91s`. `gh api` tag lookups for every action in ci.yml. Docker not touched.

Findings
- F1 (Major, confirmed) `.github/workflows/ci.yml:20,44,112` (lint, pytest): `astral-sh/setup-uv@v10` does not resolve. setup-uv publishes only full tags (`v10.0.0` ... `v10.4.2`); `gh api repos/astral-sh/setup-uv/git/ref/tags/v10` -> 404 (also v9 and v8). Both the `lint` and `pytest` jobs fail at "Set up job", and `e2e` never runs. actionlint does not check that a ref exists. Fix: pin `astral-sh/setup-uv@v10.4.2` (or a commit SHA). checkout@v7, setup-node@v7, cache@v6, cache/restore@v6 and upload-artifact@v7 resolve.
- F2 (Major, confirmed) untracked files CI needs: `git status` shows `?? e2e/`, `?? .github/`, `?? backend/app/migrations/versions/`. The pytest job runs `e2e/mock/test_mock_llm.py`, and the e2e job builds from `e2e/mock` and runs Playwright. The e2e override and the alembic run need those files in the commit, or CI is red on the first push. Add all three in the same commit.
- F3 (Minor) `ci.yml` `concurrency: ci-${{ github.ref }}` with cancel-in-progress also cancels the previous run on `push` to main, so a quick follow-up push loses the earlier run's result and its fastembed cache save. Fix: `cancel-in-progress: ${{ github.event_name == 'pull_request' }}`.
- F4 (Minor) `e2e/README.md:15` says Node 22+, CI uses Node 24. Actions are tag-pinned, not SHA-pinned (`permissions: contents: read` limits the blast radius). `postgres:latest` etc. in the system compose are unpinned (pre-existing).
- F5 (Minor, T-063) `tests/api/v1/endpoints/test_chats.py:155-173`: the three send-message error cases merged into one parametrized test (404/403/409). Coverage is kept, and it now also checks `detail` for each. No loss.
- F6 (Note, T-065) `document_service.py` `accept_upload`: the existence check and the Kafka publish are not atomic. A collection deleted in between still gets a status row plus a message. The worker already handles a missing collection, and the window is small. Not blocking.

T-063 detail: test count 176 -> 245 (HEAD has 176 test functions across backend/tests; none deleted without equivalent). Merges into parametrize keep every case: `test_clients` 2 -> 1 (3 params), `test_responses` 9 -> 4 (all cases kept as params). A normalized assert-line diff against HEAD showed 111 lines no longer verbatim. I checked about 25 of the key ones: they are present under renamed fixtures (`deps[...]` -> fixtures, `status_repo` -> `status_repository`) or inside parametrize (409 turn-in-progress, lock key/TTL, aprune, durability, RemoveMessage restore, VectorParamsDiff, owner_id, len(chat.id)==32, lifespan close x4, total_cost). conftests: all function-scoped, no module state. `FakeSessionFactory` is created per test. `test_documents.py` clears `dependency_overrides` on teardown. `autouse` is only in test_agent_orchestrator.py:333. test_code.md: Korean docstrings, success/failed names and 3+ cases hold in the files I read. Not fully diffed line by line: test_agent_orchestrator.py (2813-line diff), test_middleware, test_qdrant_repository.

T-062 detail (all OK except F1/F2): triggers PR->main and push main; `e2e` needs [lint, pytest]. The 12 required vars (POSTGRES x5, REDIS_HOST, REDIS_PASSWORD, QDRANT_URL, GOOGLE x2, SESSION_SECRET) match core/config.py, plus OPENAI_API_KEY. docker.env is written before any compose call, and it is gitignored. `--env-file docker.env` is on the service up and logs commands (needed for QDRANT_API_KEY). Health waits: api 600s, frontend 60s (the api container restarts until postgres/kafka are up; `restart: unless-stopped`). The fastembed cache saves in pytest on success, e2e restores and seeds the volume at /cache/fastembed with uid 10001 (matches the Dockerfile USER). Artifact and logs run on `failure()`. Only dummy secrets, none echoed. `e2e` needs `docker.env` to exist for the infra compose `env_file`: it does.

T-065 detail: check precedes the status row and the publish; the 404 maps through `CollectionNotFoundError.response_message` (no internals); `get_document_service` passes the new repo; the `DocumentService(` constructor is called only in dependencies/services.py (tests updated). Tests: ok/404/422 plus service-level no-record/no-publish. API_CONTRACTS.md:28 matches the code.

Migrations: 5 files, not 6 (user said 6; recheck whether one is missing or only the count was off). Chain is linear: b278b6c85c11 (root, down=None) -> 809bddacc21d -> 4fc734fe82b9 -> a1673337c0a5 -> dca49e886c7d. One head, no branches. grep for password/secret/token/url finds only column names and constraints, no secrets. `__pycache__` stays ignored.

Test gaps: no test that the e2e/CI wiring works end to end (cannot run here); the workflow itself is untested until pushed.

## CR-024 · 2026-12-18 · backend-code-reviewer · T-066 lazy fastembed load, routed-search unknown collection, CI image cache (commit 3771e9f)

Verdict: PASS_WITH_NOTES. No blocking findings.

Checks run (backend/app): `uv run pytest -q` -> `259 passed in 7.95s`. `uv run ruff check . ../tests` -> `All checks passed!`. `gh api repos/<o>/git/matching-refs/tags/v` for buildx, bake, cache, checkout, setup-node: v4, v7, v6, v7, v7 exist. `astral-sh/setup-uv@v10.4.2` is a full tag (CR-023 F1 fixed). Docker, GitHub and the postgres MCP (connection closed) not used.

Findings
- F1 (Major for prod, not blocking merge, confirmed by reading) `fastembed_embedding_client.py:_get_model`, `retrieval_service.retrieve`: the first query on an e5 collection after each restart loads the model (~66 s) inside the turn. The per-chat Redis turn lock is held (lock TTL 300 s, turn timeout 240 s, nginx `proxy_read_timeout` 300 s), so a 66 s load fits and does not trip a timeout. An empty fastembed volume (fresh deploy) adds the 2.1 GB download, which can pass 240 s. The caller sees no SSE token for ~66 s and other sends on that chat get 409. Every concurrent first query on that model parks one worker thread on the lock (anyio default limit 40, shared). Fix: startup background preload (see below), before real traffic.
- F2 (Minor, plausible) `services/agent/tools.py:118-120`: `async with session_factory()` wraps the whole `retrieve`, so a pooled DB connection is held through the model load. Concurrent first queries each hold one for up to ~66 s. Pre-existing shape, amplified by lazy load. The preload removes the practical impact.
- F3 (Minor) Loop-safety is correct: the build runs inside `_run`, which runs in `anyio.to_thread`. The loop is never blocked. A failed build raises while the lock is held, then releases it and leaves `_model=None`, so the next call retries (tested). The scheme is a plain lock, not double-checked locking. It is correct, and the uncontended hot-path cost is negligible. The comment calls it thread-safe, which is accurate. `to_thread.run_sync` is non-abandonable, so a turn timeout is delivered only after the load thread finishes.
- F4 (Minor) `tools.py` unknown-name path: the exception tuple is exactly `CollectionMetaNotFoundError, CollectionNotFoundError`. `DenseVectorNotConfiguredError` and everything else still propagate. The returned string only contains the model-supplied name and catalog names that are already in the tool description, with no internals. The catalog is built per turn (`agent_orchestrator.py:639`), so staleness is bounded to one turn: a collection created mid-turn is rejected as unknown (safe, retry next turn). The log line interpolates the LLM-chosen name via `%s` args (rule-compliant, so no injection).
- F5 (Note) CI: the bake targets are `api,frontend,mock-llm`. api and ingest-worker share `image: rag_chatbot_backend`, so `up -d` without `--build` finds the loaded images and does not rebuild. Scopes are distinct (backend, frontend, mock-llm). The Playwright key hashes the lockfile (browser version follows it), and cache-hit runs still `install-deps`. `image: rag_chatbot_frontend` only renames the built image for plain `up --build` (it rebuilds and retags, and the old `rag_chatbot_service-frontend` image is orphaned). mode=max for 3 scopes plus uv and npm caches counts against the 10 GB repo cache quota: watch for eviction. The 180 s health wait depends on a cold alembic + Kafka connect, unverified on GitHub (the run is in progress).

Tests: the concurrency test (8 `asyncio.gather` calls, 50 ms slow load, `call_count == 1`) really goes through threads. The retry test and the not-loaded-at-init test are good. The orchestrator test uses the real graph and ToolNode, and asserts `retrieve` not awaited and the ToolMessage text, so it is meaningful. Gaps: the deleted-mid-chat path is tested only at tool level, with no ToolNode. I did not open the bm25 tests. No test of the lazy-load wait through `retrieve`.

Recommendation on #4 (preload): do it as a follow-up before production traffic. It is not required to merge. Sketch: `EmbeddingClient.warmup()` (client: `await anyio.to_thread.run_sync(self._get_model)`), `EmbeddingService.warmup(model_names)` (service: resolve through the registry, log with a Korean message, swallow and log failures so a bad download never breaks startup), `CollectionMetadataRepository.list_embedding_models(db)` (distinct `embedding_model`), and in `main.py` lifespan `asyncio.create_task` of a small service function, kept in the `AsyncExitStack` and cancelled on close. It must not block `/health`.

## CR-025 · 2026-12-18 · backend-code-reviewer · T-069 backend security audit (read-only)

- Reviewed: `backend/app` auth/OAuth, endpoints, document/collection services, agent tools, CORS/middleware, exception handler, Dockerfile/.dockerignore, git history for secrets, `pip-audit`.
- Verdict: CHANGES_REQUESTED (F1, F2).
- Verification: live `curl localhost:8000` (read-only GETs + one CORS preflight); `uvx pip-audit` on `uv export --frozen` (160 vulns, 18 packages); `git log --all --name-only` / `-p -G` secret patterns (nothing found).

| # | Sev | Where | Finding | Fix | Conf. |
|---|-----|-------|---------|-----|-------|
| F1 | High | `endpoints/collections.py` (all), `endpoints/documents.py:30-190`, `services/ingestion/document_service.py`, `services/agent/tools.py:60-95` | No tenant model. Collections/documents carry no owner; every route only requires "any logged-in user", and login is open to any Google account. Any new account can list/read all chunks (`GET .../chunks`), delete any document or collection, PATCH settings, upload into any collection, and chat/search every collection (routed tool lists all collections). `requester_id` is logged only. Doc status (`documents.py:91`) has no owner check either. Unguessable ids are the only barrier. | Decide the model: (a) allowlist emails/domain at login (`upsert_user`) if the KB is shared, or (b) add `owner_id` to `collection_metadata` and `document_progress_status`, check it in every route, filter the routed tool catalog and Qdrant calls by it. Restrict collection create/delete/patch to an admin flag. | confirmed (code); not exploited live (no data change) |
| F2 | High | `schemes/requests.py:86`, `document_service.py:accept_upload` | `content` has no `max_length` and no body-size cap (uvicorn has none). One request can send hundreds of MB; the text goes into Postgres/Kafka event, then chunk, embed (OpenAI spend) and Qdrant. Kafka message limit makes publish fail after the status row exists. Authenticated DoS plus cost abuse. No rate limit anywhere (no slowapi/limits) so `POST /chats/*/messages` (LLM spend) is also unthrottled. | `Field(max_length=...)` (e.g. 1-2 MB), reject by `Content-Length` in a middleware/proxy, per-user rate limit and daily token quota on message and upload. | confirmed (code) |
| F3 | Medium | `main.py:65,93` | `/docs`, `/redoc`, `/openapi.json`, `/metrics` return 200 without auth (curl-confirmed). `/metrics` leaks route templates, traffic and in-progress counts; docs expose the full API surface. Port 8000 is host-published. | `FastAPI(docs_url=None, redoc_url=None, openapi_url=None)` outside dev; guard `/metrics` by network/Authorization (bind scrape to internal network). | confirmed |
| F4 | Medium | `requirements via uv.lock` | pip-audit: 160 advisories in 18 packages. Relevant: authlib 1.7.2 (9 ids, fixed 1.9.0/1.9.1; it does the OAuth/ID-token check), joserfc 1.7.1 (CVE-2026-119283/4), starlette 1.3.0 (PYSEC-2026-249, fix 1.3.1), cryptography 48.0.1 (fix 49/50), aiohttp 3.14.3 (17, fix 3.14.4), urllib3 2.7.0, pillow 12.2.0 (67, transitive via fastembed, no image input path found), filelock 36. Applicability per CVE not triaged. | `uv lock --upgrade-package authlib starlette joserfc cryptography aiohttp urllib3`, rerun tests; add pip-audit to CI. | confirmed (versions); exploitability not checked |
| F5 | Medium | `services/auth/google_oauth2_service.py:48-55` | `email_verified` is never checked and email is used as identity data and shown in logs. Users are keyed by `sub` so no takeover now, but any later email-based allowlist/ownership would trust an unverified claim. | Reject if `userinfo.get("email_verified") is not True`. | plausible (latent) |
| F6 | Medium | `main.py:78-81`, `core/config.py:SESSION_COOKIE_SECURE` | `oauth_state` Starlette cookie uses defaults: max_age 14 days, not `https_only`, SameSite lax. It only needs minutes. `SESSION_COOKIE_SECURE` defaults False, so the session cookie goes out over HTTP unless set (compose does not set it; remote access over HTTP per recent commit). `SESSION_SECRET` has no length check. | `max_age=600, https_only=<secure flag>`; fail startup if secure=False and non-localhost `FRONTEND_URL`; min length on secret. | confirmed (code) |
| F7 | Low | `services/auth/google_oauth2_service.py:25`, `core/oauth.py` | No PKCE (`code_challenge_method` unset). State and nonce are handled by Authlib (verified in code path: state in signed cookie, nonce in ID token). Confidential client, so PKCE is hardening only. Redirect URI comes from config, and post-login redirect is the fixed `FRONTEND_URL` (no open redirect). | `client_kwargs={"code_challenge_method": "S256"}`. | confirmed |
| F8 | Low | `models/session.py`, `repositories/auth_repository.py` | Session token stored in plaintext as the PK (DB read = account takeover); 14-day fixed TTL, no sliding or absolute re-auth; expired rows never purged; no "logout everywhere". Fixation is not possible (new random 256-bit token per login, cookie set only after callback). Logout deletes the row server-side (good) but `delete_cookie` omits path/samesite args (works by default). | Store `sha256(token)`; periodic `DELETE ... WHERE expires_at < now()`; shorter TTL. | confirmed |
| F9 | Low | `exceptions/*`, `qdrant_repository.py:362`, `model_registry.py:47` | `AppException.message` echoes user-supplied names only (collection/model/document id), no stack, SQL or paths. Unhandled errors give a generic 500 (good). Tool outputs `계산 실패: {exc}` / `arXiv 검색 실패: {exc}` (`tools.py:122,213`) go back to the LLM and can reach the user in the answer (internal URL/exception text). | Return a fixed string from tools; log the exception. | plausible |
| F10 | Low | `services/agent/tools.py:55-95,185-215`, `core/constants.py:65` | Prompt injection: ingested chunks and web/arXiv text flow into the model; only a system-prompt sentence defends. Blast radius is limited: tools are read-only, the usage tool is bound to `requester_id`, calculator is `simple_eval`. With F1 the injected text could steer the routed tool to any collection, but all collections are already readable. arXiv call uses plain `http://`. Chunks cap at 300 chars snippet. | Use https for arXiv; keep tools read-only; after F1 enforce the owner filter in the tool, not the prompt. | plausible |
| F11 | Info | `main.py:68-74` | CORS: single origin from `FRONTEND_URL`, credentials true; evil Origin preflight got 400 (curl-confirmed), no `ACAO` on simple request. `allow_methods/headers=["*"]` is loose but safe with a fixed origin. CSRF: session cookie is SameSite=Lax + HttpOnly; all state-changing routes take JSON (preflight needed) or are POST (no cookie on cross-site). No CSRF token needed today. If `FRONTEND_URL` is ever set to `*`-like or a sibling subdomain is untrusted, revisit. | None. | confirmed |

Verified OK:
- Chat IDOR: `_get_owned_chat` (`agent_orchestrator.py:289-320`) guards get/send/delete, list filters by `owner_id`, 403 body no longer leaks ids (KI-058 closed). Usage endpoint and tool are scoped to `current_user.id`.
- Upload: JSON text only. No file bytes, path, extension or archive/PDF parsing, so traversal, zip bomb and parser CVEs do not apply (re-check if file upload is added). Chunker is O(n).
- Secrets: no `.env`/`docker.env`/key file ever tracked (`git log --all --name-only`), no key-pattern hits in history (`sk-`, `tvly-`, `GOCSPX`, `AKIA`). `.dockerignore` excludes `.env`, `*.env`; env is injected via compose `env_file` at run time, not baked in.
- Containers: `WorkerImage.Dockerfile` runs `USER 10001`, app files root-owned; only `/cache/fastembed` writable. No HEALTHCHECK, unpinned-by-digest base (`python3.13-bookworm-slim` tag) - minor.
- SQL: ORM with bound params; no string-built SQL found in `repositories/`.

Not checked: Qdrant/Redis/Kafka auth and exposure (architect), frontend/nginx, Alembic data, exploit of F1/F2 against live data (read-only rule), per-CVE reachability, Langfuse payload content (traces may hold user prompts/PII), `.env` values themselves (not read).
Test gaps: no tests for cross-user access to collections/documents (F1), upload size limit, or session-expiry/logout invalidation; OAuth callback is untested with a bad/missing state.

## CR-026 · 2026-12-18 · frontend-code-reviewer · T-070 frontend security audit (read-only)

Verdict: PASS_WITH_NOTES. No Critical/High finding that is exploitable in this SPA. Static read + `npm audit`; no running app, no header probe of a built container.

| # | Sev | Where | Finding | Fix | Conf. |
|---|-----|-------|---------|-----|-------|
| F1 | Medium | `nginx.conf` (whole file) | No security headers at all: no CSP, X-Content-Type-Options, frame-ancestors/X-Frame-Options (clickjacking of the chat UI), Referrer-Policy, Permissions-Policy. CSP is the second layer behind Markdown escaping. Gotcha: no server-level `add_header` exists today, but `/assets/` and `= /index.html` already use `add_header`, so adding headers only at `server` level would be dropped there. | Put headers in one `conf.d/security-headers.inc` and `include` it in server AND each location that calls `add_header`. CSP: `default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'self'; form-action 'self' ` (+ Google OAuth is a top-level navigation, not needed in `connect-src`). Add `nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy: camera=(),microphone=(),geolocation=()`. HSTS only once TLS terminates in front (compose has none). | confirmed |
| F2 | Medium | `package.json:17` (`react-router-dom ^7.17.0`, installed react-router 7.17.0) | `npm audit --omit=dev`: react-router flagged high (backslash/tab open redirect in `<Link>`/`useNavigate`/`redirect()`, RSC/SSR hydration XSS and prototype pollution, meta-refresh XSS, ReDoS). Most are SSR/RSC/framework-mode only, which this SPA (BrowserRouter-style, Vite) does not use. Open redirect not reachable: every `navigate`/`<Navigate>` target is a static path or `/chat/${encodeURIComponent(id)}` (`useChat.ts:181,228`, `ProtectedRoute.tsx:16`, `App.tsx:24`). | `npm audit fix` / bump to the patched react-router (>7.18.4). | confirmed (advisories), not exploitable here |
| F3 | Low | `nginx.conf:2` | `server_tokens` not set: `Server: nginx/<version>` and version on error pages. | `server_tokens off;` | confirmed |
| F4 | Low | `nginx.conf:15-16` | `X-Forwarded-For $proxy_add_x_forwarded_for` appends to a client-supplied XFF, and `Host $http_host` forwards the client Host. If the backend logs/rate-limits on XFF or builds absolute URLs from Host (OAuth redirect_uri), a client can spoof. Nothing on the frontend side depends on it. | `proxy_set_header X-Forwarded-For $remote_addr;` unless a trusted LB sits in front; make the backend use a fixed public base URL for OAuth callbacks. | plausible |
| F5 | Low | `npm audit` (full) | 21 vulns (2 critical, 7 high, 12 moderate). All but react-router are dev/build-time: vite 8.0.16 (critical dev-server RCE / fs.allow, applies only to `npm run dev` exposed on a network, not to the nginx image), cross-spawn, postcss, nanoid, browserslist, brace-expansion, source-map-js, zod (high, devDep chain). Nothing from these ships in `dist`. | `npm audit fix` in a dependency bump task; keep `vite` dev server on localhost. | confirmed |
| F6 | Low | `backend/app/core/config.py:40` (out of scope, noted) | `SESSION_COOKIE_SECURE` defaults False. Cookie is HttpOnly + SameSite=Lax (good). Only matters once served over HTTPS. | Set True in the HTTPS deployment. | confirmed |

Verified OK (checked, no finding):
- XSS: `grep` finds no `dangerouslySetInnerHTML`, `innerHTML`, `rehype-raw`, `eval` in `src/`. `Markdown.tsx` keeps react-markdown default `urlTransform`; `a` goes through `safeHttpUrl` (http/https only, `javascript:`/`data:`/relative fall back to plain text), `target=_blank rel="noopener noreferrer"`. `img` now renders alt text only (the CR-018 tracking-pixel note is closed). Citation title, snippet, collectionName and filenames are React text children; web citation URL uses `safeHttpUrl` (`MessageBubble.tsx:32`).
- Auth: no `localStorage`/`sessionStorage`/`document.cookie` use; session is the backend HttpOnly `session` cookie, requests use `credentials: 'include'` via `lib/api/client.ts`. Login is a fixed-URL redirect (`auth.ts:12`), there is no `next`/`returnTo` param anywhere, so no open redirect. Logout is `POST`, and `AuthContext.tsx:43` clears the query cache.
- Build: `dist/assets` has 0 `.map` files (Vite default `build.sourcemap` false, not overridden). The only env var is `VITE_API_BASE` (a URL, `lib/config.ts:3`); no secrets. `.env*` is gitignored/dockerignored.
- nginx: `/api/` is the only proxied path, 50m cap is scoped to it (backend `content` max length is KI-101). Dotfiles: `dist` contains only `public/` + build output, so nothing like `.git` is served.
- Dockerfile: runtime is `nginxinc/nginx-unprivileged` (uid 101, port 8080, non-root); `.dockerignore` excludes `node_modules`, `dist`, `.env*`, `*.local`, `.git`. Tag line ignored (T-068). Build stage runs as root, which is normal for a discarded stage.

Not checked: running container headers (`curl -I`), TLS/HSTS (no TLS in the stack), backend OAuth state/redirect validation (CR-025 scope), compose port exposure, a CSP report against the real bundle (needs a browser pass: verify inline styles and fonts load before enforcing).

## CR-027 · 2026-12-18 · frontend-code-reviewer · T-075 review of T-068 (nginx base image bump)

Verdict: PASS_WITH_NOTES. Scope: `frontend/Dockerfile:10` only (`nginx-unprivileged` 1.28.0-alpine -> 1.30.6-alpine). Dev/PM evidence accepted (build, `nginx -t`, uid 101, :8080, SPA 200, KI-018 502 behavior, /api 401 through the stack). I did not re-run the container checks. I ran `docker run --rm nginx:1.30.9-alpine nginx -v` = nginx/1.30.9 (image exists) and `node:24-alpine node -v` = v24.24.0.

Findings
- Minor, `Dockerfile:10`: 1.30.6 is not the newest upstream stable (1.30.9). The later fixes include the resolver use-after-free. Exposure is low: `resolver 127.0.0.11` is Docker's embedded DNS, so an attacker would need to control DNS answers inside the compose network. Not blocking. Confidence: confirmed (version), plausible (reachability).
- Minor, `Dockerfile:2`: build stage `node:24.8.0-alpine` is behind the 24.x line (current v24.24.0). It is a discarded stage, so nothing ships in the image, but it is the toolchain that builds `dist` (supply-chain and Node CVE fixes). Suggest bumping to the latest 24.x patch (24.24.0 at review time) in a follow-up, then rerun `npm run build`. Not blocking.

Recommendation on the open question: (a) keep 1.30.6-unprivileged, bump to the 1.30.9 unprivileged tag when it is published.
- (b) is not a one-line change. The official image runs as root with `pid /run/nginx.pid`, temp paths under `/var/cache/nginx`, and listens on 80. Going non-root means a custom top-level `nginx.conf` (pid and `*_temp_path` under `/tmp`, listen 8080), `USER 101` plus chown of cache/log paths. That replaces the maintained non-root setup with our own, and it touches the nginx.conf that T-073 is editing. It is small in size, but it carries a real regression risk (permission failures at startup) for a low-exposure advisory.
- (a) costs nothing now and removes the 1.28 -> 1.30 gap. Re-check the tag list and bump again as a one-line change (the tag only needs to exist, then `docker build` + `nginx -v` + `id -u`).
- Only choose (b) if the resolver advisory is judged exploitable here, and then only after T-073 lands.

Not checked: runtime behavior of 1.30.6 beyond the supplied evidence, per-advisory reachability, image digest pinning (tag-only pin, same as before).
No new KI rows (both notes are non-blocking and recorded here).

## CR-028 · 2026-12-18 · frontend-code-reviewer · T-077 review of T-073 (CR-026 frontend security fixes)

Verdict: PASS_WITH_NOTES. Scope: `frontend/security-headers.conf`, `nginx.conf`, `package.json`, `package-lock.json`, `Dockerfile:12` (COPY only).

Verified (static trace; logged-in pages not run in a browser)
- CSP vs code: no `style={}` prop, `<style>`, `dangerouslySetInnerHTML` anywhere in `src/`. React's `style` prop is CSSOM-based and is not blocked by `style-src` anyway; Tailwind v4 is one external `/assets/*.css`. Built `dist/index.html` has only an external module script and an external stylesheet (no inline script/style). No web fonts, no `@import` of remote CSS. The only `fetch` is `lib/api/client.ts:39` to `API_BASE` (same-origin `/api`), so `connect-src 'self'` holds (assumes `VITE_API_BASE` is unset or relative in the image).
- Markdown: `Markdown.tsx:25` renders `img` as alt text only, so no external image is requested; CSP `img-src` is not exercised by chat content. Links are `safeHttpUrl`-gated `<a>` (navigation, not covered by CSP).
- Avatar: `Layout.tsx:105` loads `user.picture` (Google `lh3.googleusercontent.com`), matched by `https://*.googleusercontent.com`. Any non-Google picture host would be blocked and show a broken image (no `onError` fallback).
- Headers: each static location includes the snippet (add_header inheritance handled); `always` covers 404. `/api/` has none (acceptable; JSON).
- Lockfile: diffing non-dev packages old vs new gives only react-router and react-router-dom 7.17.0 -> 7.18.8 and set-cookie-parser 2.7.2 -> 2.7.3 (react-router's dep). The vite/rolldown/keyv/flat-cache/minimatch bumps are all `dev: true`. No unexpected prod changes.

Findings
- Minor (KI-115), `nginx.conf:16`: `X-Forwarded-For $remote_addr` is correct while nginx is the edge. Behind Caddy/`tailscale serve` (D-019) `$remote_addr` becomes the proxy IP, so the backend loses the real client IP. Backend currently never reads XFF/`request.client` (grep empty), so no impact today. Fix when D-019 lands: `set_real_ip_from <proxy>; real_ip_header X-Forwarded-For;` (ngx_http_realip) and keep `$remote_addr`, or revert to `$proxy_add_x_forwarded_for` only for the trusted-proxy case.
- Minor (KI-116), `security-headers.conf:6`, `nginx.conf:/api/`: `/api/` responses carry no `X-Content-Type-Options`. Backend JSON/upload endpoints set it only if the backend does. Plausible, low risk; add the header in the `/api/` location (separate add_header, nosniff only) or confirm backend sets it.
- Note: `Host $http_host` is still forwarded as sent (CR-026 F4 second half); no Host-based logic in the backend seen. No new KI.
- Note: no HSTS (no TLS in stack); add when HTTPS terminates in front.

Not checked: browser run of chat/documents/avatar under the CSP (no logged-in session), `VITE_API_BASE` value in the image build, build/lint rerun (PM re-ran). KI-110..113 can be RESOLVED by PM.

## CR-029 · 2026-12-18 · backend-code-reviewer · T-078 review of T-074 (CR-025 / KI-101..105 backend fixes)

Verdict: PASS_WITH_NOTES. Scope: `core/config.py`, `core/constants.py`, `main.py`, `schemes/requests.py`, `google_oauth2_service.py`, `exceptions/auth.py`, `uv.lock`, new tests.

Verified
- KI-101: `DocumentUploadedEvent.to_bytes()` is `model_dump_json().encode()` (`schemes/events/ingestion.py:11`): pydantic emits raw UTF-8 (no `\uXXXX` for Korean), so 250k chars x 4 B (emoji) = 1.0 MB fits the 1 MiB default of `AIOKafkaProducer` (`kafka_client.py:14`, no `max_request_size` set). Reasoning holds for printable text.
- KI-104: strict `is not True`; the 403 is raised before `upsert_user`, so no user row is created. Layering/logging OK.
- KI-105/102: `max_age=600`, `openapi_url=None` also drops /docs and /redoc (subprocess test covers it).
- KI-103: installed venv = fastapi 0.136.3 (`Requires-Dist: starlette>=0.46.0`) + starlette 1.10.0 + Authlib 1.9.12; `import` of the stack works. Authlib 1.8 breaking change: `httpx_client` now needs `httpx2`; the starlette client imports it (`starlette_client/apps.py:9`) and `httpx2 2.13.0` is in the lock/venv, so OK. The other 1.8 breaking change (id_token alg) is server-side only, unused. Callback path not exercised against real Google.

Findings
- Minor (KI-130), `core/config.py:30-34` / `document_service.py:67-81`: the "1,000,000 B" bound ignores JSON escaping. 250,000 control chars (e.g. `\x00`) serialize to 6 B each = 1,500,009 B (measured) > 1 MiB, passes the 422 check, `send_and_wait` raises `MessageSizeTooLargeError` -> 500. The status row is already created before publish (`document_service.py:67`), so a `pending` row is orphaned forever. Fix: size-check `len(event.to_bytes())` before `create()` (raise a 413/422 `AppException`), or create the status row after a successful publish, or set `max_request_size` with the broker.
- Minor (KI-131), `document_service.py:67-81`: pre-existing, publish failure of any kind leaves an orphan `pending` status row (no compensation). Same fix as KI-130.
- Minor (KI-132), `google_oauth2_service.py:55`: the 403 is returned as JSON on the browser callback navigation (user sees raw JSON, not an SPA page). Fix: redirect to `FRONTEND_URL/login?error=email_not_verified`. UX only.
- Note: `.env`-less import of `main` fails (SESSION_SECRET required) as before; `schemes/requests.py` now imports `core.config` at import time (fine, config is a singleton).

Not checked: real Google login with authlib 1.9, pip-audit rerun, pytest/ruff (PM re-ran: 163 passed). Tests: no test asserts the 422 boundary at exactly 250,000/250,001 chars from the endpoint level (not verified whether `test_documents.py` does it); no test for the oversize-bytes path (KI-130).

## CR-030 · 2026-12-18 · frontend-code-reviewer · T-082 review of T-079 (KI-116 nosniff, Node bump, ARCHITECTURE line)

Verdict: PASS. Scope: `frontend/Dockerfile`, `frontend/nginx.conf`, `frontend/security-headers.conf`, `docs/ARCHITECTURE.md:67`.

Verified
- `nginx.conf` `/api/`: the only `add_header` in the location, none at server level, so there is no inheritance loss and no duplicate. `proxy_pass` forwards the backend headers unchanged; the backend sends no nosniff (dev curl: exactly one header). `always` covers the 401/502 error responses.
- KI-116 is fully fixed: `/api/` now sends `X-Content-Type-Options: nosniff`. It deliberately omits CSP (JSON only), as the comment says.
- Dockerfile: node 24.24.0 build stage only (not in the runtime image). The same diff also moves nginx-unprivileged 1.28.0 -> 1.30.6 and adds the snippet COPY; the snippet COPY is T-073, not re-reviewed. Dev's docker build + `nginx -t` cover the nginx bump.
- Doc line vs config: "every static location includes the snippet" (/assets/, = /index.html, /) true; the snippet holds CSP, nosniff, Referrer-Policy, Permissions-Policy, so the list is true; "/api/ adds only nosniff" true; `server_tokens off` true; `X-Forwarded-For $remote_addr` plus the KI-115 note true.

Findings: none.
Notes: the doc does not name the nginx 1.30.6 bump (not needed). I did not rerun docker build, lint or build (dev's evidence taken as given).

## CR-031 · 2026-12-18 · backend-code-reviewer · T-081 review of T-080 (KI-130/KI-131 fix; addendum to CR-029)

Verdict: PASS_WITH_NOTES. KI-130 and KI-131 are fixed for the stated scenarios. Scope: `document_service.py:62-104`, `kafka_client.py:13-34`, `clients/__init__.py`, `constants.py` tail, `exceptions/document.py`, `tests/services/test_document_service.py`, API_CONTRACTS documents row.

Verified
- Size calc: `exceeds_max_request_size` calls `DefaultRecordBatchBuilder.estimate_size_in_bytes(key_bytes, value, [])`, the same call aiokafka `_serialize` makes (`producer.py:400`, headers `None or []`) and compares with `>` against the same constant now passed as `max_request_size`. It is a pre-compression upper bound, so the compression setting does not matter (none set). Broker `message.max.bytes` default 1,048,588 is above 1,048,576, so the broker is not hit first (the config.py comment already says to raise both together).
- Transactions: `create()` commits and refreshes before publish (row committed, visible to the worker); `delete()` commits itself on the same session. A Kafka exception does not touch the DB session, so the session is usable. Delete only runs after create succeeded. The original exception is re-raised.
- Logging only in the service layer, with `logger.exception` and %-style args. Docstrings and comments are Korean. The 422 test asserts that neither create nor publish is awaited. The publish-error test asserts delete with the right id.

Findings (all Minor)
- KI-133, `document_service.py:90-104`: cleanup is not guarded. (a) If `delete()` raises (DB down), the new exception replaces the Kafka one (the original stays in the traceback via chaining and in the log, but the row stays orphaned). (b) `except Exception` does not catch `CancelledError`; a client disconnect or timeout during `send_and_wait` leaves the pending row. (c) An ambiguous failure (publish timeout after the broker wrote the record) deletes the row but the event is still consumed; the worker then finds no row (`runner.py:175` `get` returns None; I did not trace the handling). Rare. Fix: wrap delete in its own try/except with logger.exception; consider `except BaseException` or a `finally`-style cleanup; accept (c).
- KI-134, `core/config.py:30-33`: the comment still says "4 bytes/char worst case = 1,000,000 B", which is wrong for control chars (6 B/char) and is the root of KI-130. Doc only; the runtime guard now covers it. Fix: mention the 422 guard.
- KI-135, `api/v1/endpoints/documents.py` docstring lacks the new 422 `DocumentTooLargeError` (API_CONTRACTS has it). Doc only.
- Note: `exceeds_max_request_size` is a module-level function in `clients/` and is imported by the service; layering is fine. `HTTP_422_UNPROCESSABLE_CONTENT` needs starlette >= 0.48 (the lock has 1.10.0, fine).

Not checked: a real broker end-to-end send of a ~1.5 MB event, pytest/ruff rerun (PM: 166 passed, clean). Coverage gap: no test for delete failing during cleanup, and no endpoint-level test for the 422 from oversize bytes.


## CR-032 · 2026-12-18 · backend-code-reviewer · T-084 review of T-083 (image pins/bumps, KI-136/KI-129)

Verdict: PASS_WITH_NOTES. Scope: `system-docker-compose.yaml`, `monitoring-docker-compose.yaml`, `backend/app/WorkerImage.Dockerfile`, `monitoring/prometheus/prometheus.yml`, `monitoring/grafana/provisioning/datasources/*.yml`. No blocking finding.

Verified
- Postgres: mount is `postgres_data:/var/lib/postgresql` (parent dir), which is the PG18 layout (`/var/lib/postgresql/18/docker`); 18.4 -> 18.7 is a minor bump, same data dir, no pg_upgrade needed. OK.
- postgres-exporter v0.21.1: ran a throwaway container with the same `DATA_SOURCE_USER/PASS/URI` env. It starts and listens on :9187, with the WARN "Configuring the data source via environment variable is DEPRECATED" (flag `--datasource.uri`). Still works today -> KI-138.
- Prometheus 3.17: `prometheus.yml` uses only `global`/`static_configs`/`metrics_path`/`authorization.credentials_file`; none removed. Dev's `promtool check config` SUCCESS covers it. Grafana: provisioning is only two datasources (apiVersion 1, proxy, url), no dashboards/alerting/plugins, so 12.0 -> 12.4 has nothing that can break. The "not run" grafana provisioning check is low-risk. Grafana data volume upgrades forward only (no rollback to 12.0).
- Backend base: trixie = Debian 13, glibc 2.41, Python 3.13.18. The lock's psycopg[binary], asyncpg, onnxruntime/fastembed are manylinux wheels (glibc >= 2.17 or 2.28), so the newer glibc is fine. The dev build + `import main`/ingest_worker + uid 10001 evidence stands. `uv 0.14.0` pinned with `--frozen`, which is fine.
- Redis 8.8.6 / Qdrant v1.18.3 / Kafka 4.3.2: patch bumps. redis_data and qdrant_storage are unchanged.

Findings
- Minor (KI-138), `monitoring-docker-compose.yaml:80-88`: `DATA_SOURCE_URI/USER/PASS` are deprecated in v0.21 (WARN confirmed). They will probably be removed in a later release, and the exporter would then start with no DSN. Fix: `exec /bin/postgres_exporter --datasource.uri="postgres:5432/$$POSTGRES_DB?sslmode=disable"` (user/pass need `--datasource.user-file/--datasource.pass-file`, so write them to /tmp in the entrypoint as the qdrant job does). Not urgent while the tag is pinned.
- Minor (KI-139), `monitoring-docker-compose.yaml:106`: `--kafka.version=3.9.0` while the broker is now 4.3.2. It is pre-existing (the broker was already 4.3.1 via latest). Plausible only: the exporter may mis-negotiate newer protocol features. Live scrape was not run, so check `kafka_brokers` / consumer-group metrics in Prometheus.

Not checked: live scrapes of all exporters, Grafana 12.4 boot against the real volume, RedisInsight 3.12 starting on the old volume (one-way upgrade, no rollback; back up `redis_insight_data` if it matters), kafka-ui v0.7.2 (digest the same as latest per dev). No tests apply (infra only).
