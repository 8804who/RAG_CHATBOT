import fs from 'node:fs'

import { closeDb, MAIN_USER, OTHER_USER, seedSession } from './db'
import { API_URL, MOCK_URL } from './env'
import { AUTH_DIR, SESSION_PATH, sessionCookies, STATE_PATH } from './session-file'

async function waitFor(url: string, what: string, hint: string, timeoutMs: number): Promise<void> {
  const deadline = Date.now() + timeoutMs
  let last = ''
  do {
    try {
      const res = await fetch(url, { signal: AbortSignal.timeout(3_000) })
      if (res.ok) return
      last = `HTTP ${res.status}`
    } catch (e) {
      last = e instanceof Error ? e.message : String(e)
    }
    await new Promise((r) => setTimeout(r, 1_000))
  } while (Date.now() < deadline)
  throw new Error(`E2E preflight: ${what} unreachable at ${url} after ${timeoutMs / 1000}s (${last}). ${hint}`)
}

// Seeds the main user + session (cookie goes into the shared storageState) and
// ensures the "other user" row exists for the 403 test.
export default async function globalSetup(): Promise<void> {
  // 컨테이너 api는 기동 시 alembic을 먼저 돌리므로 최대 60초 기다린다.
  await waitFor(`${API_URL}/health`, 'API', 'Start the backend (see e2e/README.md) or set E2E_API_URL.', 60_000)
  if (MOCK_URL) {
    await waitFor(`${MOCK_URL}/openapi.json`, 'OpenAI mock', 'Start e2e/mock or set E2E_MOCK_URL (empty skips this check).', 5_000)
  }
  const main = await seedSession(MAIN_USER)
  await seedSession(OTHER_USER)
  fs.mkdirSync(AUTH_DIR, { recursive: true })
  fs.writeFileSync(SESSION_PATH, JSON.stringify({ userId: main.userId, token: main.token }))
  fs.writeFileSync(
    STATE_PATH,
    JSON.stringify({ cookies: sessionCookies(main.token, main.expiresAt), origins: [] }),
  )
  await closeDb()
}
