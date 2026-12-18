import { expect, test as base, type APIRequestContext, type Page } from '@playwright/test'

import { clearE2eChats } from './db'
import { API_URL } from './env'

export const EMBED_MODEL = 'text-embedding-3-small'
export const CHAT_MODEL = 'gpt-4o-mini'
export const INGEST_TIMEOUT_MS = Number(process.env.E2E_INGEST_TIMEOUT_MS ?? 90_000)

/** Unique, sortable-by-time name; `e2e-` is the prefix teardown sweeps. */
export function uniqueName(label: string): string {
  return `e2e-${label}-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`
}

export interface Api {
  createCollection: (opts?: { label?: string; sparse?: boolean; description?: string }) => Promise<string>
  deleteCollection: (name: string) => Promise<void>
  /** Uploads through the API and waits until the worker reports INDEXED. */
  ingestIndexed: (collection: string, filename: string, content: string) => Promise<string>
  createChat: (collection: string | null) => Promise<string>
  deleteChat: (chatId: string) => Promise<void>
  request: APIRequestContext
}

export const SAMPLE_DOC = [
  '# 사내 휴가 정책',
  '',
  '연차는 입사 1년 후 15일이 부여되며, 미사용 연차는 다음 해 3월까지 사용할 수 있습니다.',
  '',
  '## 병가',
  '',
  '병가는 연 10일까지 증빙 없이 사용할 수 있습니다.',
].join('\n')

function makeApi(request: APIRequestContext, ownedCollections: string[]): Api {
  const api: Api = {
    request,
    async createCollection({ label = 'col', sparse = true, description } = {}) {
      const name = uniqueName(label)
      const res = await request.post(`${API_URL}/api/v1/collections`, {
        data: {
          collection_name: name,
          dense_vectors: { dense: { size: 1536, distance: 'Cosine', on_disk: false } },
          sparse_vectors: sparse ? { sparse: { modifier: 'idf', on_disk: false } } : {},
          embedding_model: { name: EMBED_MODEL, dimension: 1536, normalize: true },
          on_disk_payload: true,
          description,
        },
      })
      expect(res.status(), `create collection ${name}`).toBe(201)
      ownedCollections.push(name)
      return name
    },
    async deleteCollection(name) {
      await request.delete(`${API_URL}/api/v1/collections/${encodeURIComponent(name)}`)
    },
    async ingestIndexed(collection, filename, content) {
      const base = `${API_URL}/api/v1/collections/${encodeURIComponent(collection)}/documents`
      const res = await request.post(base, { data: { filename, content } })
      expect(res.status()).toBe(202)
      const { document_id: id } = (await res.json()) as { document_id: string }
      await expect
        .poll(
          async () => ((await (await request.get(`${base}/${id}/status`)).json()) as { status: string }).status,
          { timeout: INGEST_TIMEOUT_MS, message: `document ${filename} should reach INDEXED` },
        )
        .toBe('INDEXED')
      return id
    },
    async createChat(collection) {
      const res = await request.post(`${API_URL}/api/v1/chats`, {
        data: { collection_name: collection ?? undefined, chat_model: CHAT_MODEL },
      })
      expect(res.status()).toBe(201)
      return ((await res.json()) as { id: string }).id
    },
    async deleteChat(chatId) {
      await request.delete(`${API_URL}/api/v1/chats/${encodeURIComponent(chatId)}`)
    },
  }
  return api
}

// `api` shares the page's cookies (context.request), and removes every
// collection it created once the test ends, pass or fail.
export const test = base.extend<{ api: Api }>({
  // auto: runs for every test so chats/collections never leak between tests.
  api: [
    async ({ context }, use) => {
      const owned: string[] = []
      const api = makeApi(context.request, owned)
      await use(api)
      for (const name of owned) await api.deleteCollection(name)
      await clearE2eChats()
    },
    { auto: true },
  ],
})

export { expect }

/** Chat id from /chat/:id once the first message created the chat. */
export async function chatIdFromUrl(page: Page): Promise<string> {
  await page.waitForURL(/\/chat\/[^/?#]+$/)
  return decodeURIComponent(new URL(page.url()).pathname.split('/').pop() ?? '')
}

/** Types into the chat box and presses Enter. */
export async function sendChat(page: Page, text: string): Promise<void> {
  const box = page.getByRole('textbox', { name: 'Message' })
  await box.fill(text)
  await box.press('Enter')
}

export const MOCK_ANSWER = /\[mock\] 검색 결과를 바탕으로 한 답변입니다/
