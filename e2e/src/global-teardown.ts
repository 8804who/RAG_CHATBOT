import fs from 'node:fs'

import { request } from '@playwright/test'

import { clearAllE2eSessions, clearE2eChats, closeDb } from './db'
import { API_URL } from './env'
import { AUTH_DIR, readStoredSession } from './session-file'

const E2E_PREFIX = 'e2e-'

// Safety net for tests that crashed before their own cleanup: drop leftover
// `e2e-*` collections (via the API, so Qdrant + meta go together), all chats of
// the E2E users, then every E2E session.
export default async function globalTeardown(): Promise<void> {
  try {
    const { token } = readStoredSession()
    const api = await request.newContext({ baseURL: API_URL, extraHTTPHeaders: { Cookie: `session=${token}` } })
    const res = await api.get('/api/v1/collections')
    if (res.ok()) {
      const body = (await res.json()) as { collections: { name: string }[] }
      for (const c of body.collections.filter((x) => x.name.startsWith(E2E_PREFIX))) {
        await api.delete(`/api/v1/collections/${encodeURIComponent(c.name)}`)
      }
    }
    await api.dispose()
  } catch {
    // Backend down or session already gone: DB cleanup below still runs.
  }
  await clearE2eChats()
  await clearAllE2eSessions()
  await closeDb()
  fs.rmSync(AUTH_DIR, { recursive: true, force: true })
}
