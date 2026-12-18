# UI E2E (Playwright)

Drives the real SPA (:5173) -> FastAPI (:8000) -> Postgres/Redis/Qdrant/Kafka -> ingest
worker in a browser. Only external services are mocked: OpenAI (chat + embeddings) by
`e2e/mock/mock_llm.py`, Langfuse and Tavily by leaving their keys empty, Google OAuth by
seeding a user + `google_sessions` row and sending it as the `session` cookie.
`eval/` stays API-only and is untouched.

Layout: `tests/` (auth, collections, documents, chat, my-page + responsive), `src/env.ts` (env defaults), `src/db.ts`
(seed/cleanup), `src/fixtures.ts` (`api` helper, auto cleanup), `mock/` (LLM mock, owned by
backend-developer).

## Prerequisites

- Node 24 (same as CI), `cd e2e && npm install && npx playwright install chromium`.
- `e2e/.env` (copy `.env.example`; Postgres creds match `docker.env`).
- Downloads: fastembed models load lazily on their first embed call, so nothing downloads at
  import and the api passes `/health` in ~15 s even with an empty cache. Tests never select
  `intfloat/multilingual-e5-large` (~2 GB); dense embeddings use `text-embedding-3-small` via
  the mock. The sparse `Qdrant/bm25` model (small) is fetched on the first ingest or hybrid
  search, so that run needs internet.

## Local dev stack

Each in its own terminal, repo root.

```bash
docker compose -f system-docker-compose.yaml up -d                     # 1. infra
cd backend/app && uv run python ../../e2e/mock/mock_llm.py             # 2. OpenAI mock (:9100)
# 3. backend (run `uv run alembic upgrade head` once), pointed at the mock
export OPENAI_BASE_URL=http://localhost:9100/v1 OPENAI_API_KEY=sk-mock \
       LANGFUSE_PUBLIC_KEY= LANGFUSE_SECRET_KEY= TAVILY_API_KEY= INGEST_MAX_RETRIES=1
uv run uvicorn main:app --port 8000
uv run python -m workers.ingest_worker                                 # 4. SAME env as step 3
cd frontend && npm run dev                                             # 5. :5173, proxies /api -> :8000
cd e2e && npx playwright test                                          # 6. defaults need no env
```

Local runs share the dev Postgres/Qdrant. Tests clean up what they create, but an unpinned
("Agent chooses") chat also searches your own collections; ones on the local e5 model embed on
CPU and can slow those turns. CI starts from an empty database.

Env (all defaults match this stack): `E2E_BASE_URL=http://localhost:5173`,
`E2E_MOCK_URL=http://localhost:9100`, `POSTGRES_*` from `.env` (same as `docker.env`).

## Docker containers (same as CI)

```bash
# infra: only these 4 services (the system compose also has Insight/Kafka UI, not needed)
docker compose -f system-docker-compose.yaml up -d postgres redis qdrant kafka
# api + frontend + ingest-worker + mock-llm (INGEST_MAX_RETRIES=1, OPENAI_BASE_URL=mock-llm).
# --env-file docker.env fills QDRANT_API_KEY from QDRANT__SERVICE__API_KEY; without it Qdrant answers 401.
docker compose --env-file docker.env -f service-docker-compose.yaml -f e2e/mock/docker-compose.e2e.yaml up -d --build
cd e2e && CI=true E2E_BASE_URL=http://localhost:5173 E2E_MOCK_URL=http://localhost:9100 \
  POSTGRES_HOST=localhost POSTGRES_PORT=5432 npx playwright test   # user/password/db from e2e/.env
```

The frontend container (nginx, :5173) proxies `/api` to the api container, so `E2E_API_URL`
can stay unset. `mock-llm` is published on `127.0.0.1:9100` only, for the global-setup
check. Set `E2E_MOCK_URL=` (empty) to skip that check.

## CI

`.github/workflows/ci.yml` runs on PRs to `main` and pushes to `main`: `lint` and `pytest`
in parallel, then `e2e` (`needs` both).

- `e2e` writes a dummy `docker.env` (gitignored; the infra file and the e2e override both read
  it) and starts only `postgres redis qdrant kafka`. It builds the `api` (shared with
  ingest-worker), `frontend` and `mock-llm` images with `docker/bake-action` straight from the
  compose files, using the GitHub Actions layer cache (one scope per image), and loads them.
  Then it runs `up -d` without `--build` and `--env-file docker.env`, waits up to 3 min for
  `/health` and 60 s for `:5173`, and runs Playwright with `CI=true` and the same Postgres creds.
- Playwright's Chromium is cached in `~/.cache/ms-playwright`, keyed on the
  `e2e/package-lock.json` hash. On a hit only `playwright install-deps chromium` runs (the apt
  packages aren't cached).
- `CI` set: `forbidOnly`, 1 retry, `list` + `html` reporters (`open: never`), trace kept on
  failure. On failure the job dumps `docker compose logs` for api, ingest-worker and mock-llm
  and uploads `e2e/playwright-report` + `e2e/test-results` as the `playwright-report` artifact.
- Global setup also polls `GET {E2E_API_URL}/health` for up to 60s (the api container runs
  alembic first) and fails clearly if the API or the mock (`/openapi.json`) is unreachable.
- No model cache: pytest mocks fastembed and downloads nothing; the containers only fetch
  `Qdrant/bm25` on the first ingest.
- The api container runs `alembic upgrade head`, so the migration files under
  `backend/app/migrations/versions/` must be in git for the CI stack to get a schema.

## Run

```bash
cd e2e
npm run typecheck                      # tsc --noEmit
npx playwright test --list             # 79 tests
npx playwright test                    # everything (serial, 1 worker)
npx playwright test tests/chat.spec.ts # one feature
npx playwright test -g "LLM 500"       # one case
npm run test:report                    # HTML report; traces/screenshots kept on failure
```

Env vars (see `.env.example`): `E2E_BASE_URL`, `E2E_API_URL` (default = base URL; a different
host also gets the session cookie), `E2E_MOCK_URL`, `POSTGRES_HOST/PORT/USER/PASSWORD/DB`,
`E2E_INGEST_TIMEOUT_MS` (default 90000), `CI`.

## What the harness does to your data

- Global setup seeds users `rag-e2e@playwright.local` (main) and `rag-e2e-other@playwright.local`
  (403 case) plus one 1h session each; main's cookie goes in `.auth/state.json`.
- Every test creates uniquely named `e2e-*` collections, and the `api` fixture deletes them
  and all chats of the two users after each test. Global teardown sweeps leftover `e2e-*`
  collections, chats and all E2E sessions. The auth logout test uses its own session.
- Collections are global in this app, so run against a dev stack, not a shared one.

## Notes

- Mock markers go inside the chat or document text: `[e2e:llm-500]`, `[e2e:stream-cut]`,
  `[e2e:slow]` (8s), `[e2e:embed-fail]`.
- Tests asserting an error state that comes from a GET wait up to 20s: react-query retries
  3x (about 7s) before showing the error.
- Playwright requires `export default` for the config and global setup/teardown; all other
  code uses named exports.
- Not covered: the real Google OAuth redirect, real OpenAI, Langfuse/Tavily.
