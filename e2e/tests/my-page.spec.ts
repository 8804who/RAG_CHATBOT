import type { Page } from '@playwright/test'

import { CHAT_MODEL, EMBED_MODEL, expect, INGEST_TIMEOUT_MS, MOCK_ANSWER, SAMPLE_DOC, sendChat, test, uniqueName } from '../src/fixtures'

interface UsageBody {
  embedding: { model: string; document_count: number; total_tokens: number }[]
  chat: { model: string; message_count: number; total_tokens: number }[]
  total_cost: number
  currency: string
}

async function usage(page: Page): Promise<UsageBody> {
  const res = await page.request.get('/api/v1/usage/stats')
  expect(res.status()).toBe(200)
  return (await res.json()) as UsageBody
}

const chatMessages = (u: UsageBody) => u.chat.find((r) => r.model === CHAT_MODEL)?.message_count ?? 0
const embeddedDocs = (u: UsageBody) => u.embedding.find((r) => r.model === EMBED_MODEL)?.document_count ?? 0

test.describe('my page', () => {
  test('usage stats load and the page shows the account', async ({ page }) => {
    await page.goto('/my')
    await expect(page.getByRole('heading', { name: 'My usage', level: 1 })).toBeVisible()
    await expect(page.getByText(/Token usage and estimated cost for rag-e2e@playwright.local/)).toBeVisible()
    await expect(page.getByText('Total estimated cost')).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Embedding (ingestion)' })).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Chat', exact: true })).toBeVisible()
  })

  test('usage reflects a chat turn and an ingested document', async ({ page, api }) => {
    test.setTimeout(INGEST_TIMEOUT_MS + 60_000)
    const before = await usage(page)

    const collection = await api.createCollection({ label: 'usage' })
    await api.ingestIndexed(collection, `${uniqueName('usage')}.md`, SAMPLE_DOC)
    await page.goto('/chat')
    // Pin the chat: an unpinned agent also searches any non-test collections in a shared dev DB
    // (e.g. local e5 ones), whose CPU embedding can exceed the answer timeout.
    await page.getByLabel('Collection', { exact: true }).selectOption(collection)
    await sendChat(page, '사용량 확인용 질문')
    await expect(page.getByRole('log', { name: 'Conversation' }).getByText(MOCK_ANSWER)).toBeVisible()

    // Usage rows are written by the backend as part of the turn / ingest.
    await expect.poll(async () => chatMessages(await usage(page))).toBe(chatMessages(before) + 1)
    await expect.poll(async () => embeddedDocs(await usage(page))).toBeGreaterThan(embeddedDocs(before))
    const after = await usage(page)

    await page.goto('/my')
    const chatRow = page.getByRole('row').filter({ hasText: CHAT_MODEL })
    await expect(chatRow.getByRole('cell').nth(1)).toHaveText(chatMessages(after).toLocaleString())
    const embedRow = page.getByRole('row').filter({ hasText: EMBED_MODEL })
    await expect(embedRow.getByRole('cell').nth(1)).toHaveText(embeddedDocs(after).toLocaleString())
    // The total also appears in a table cell when one model holds all the cost, so match the headline only.
    await expect(page.getByRole('paragraph').filter({ hasText: `${after.currency} ${after.total_cost.toFixed(4)}` })).toBeVisible()
  })

  test('load failure shows a readable message', async ({ page }) => {
    await page.route('**/api/v1/usage/stats', (route) =>
      route.fulfill({ status: 500, contentType: 'application/json', body: '{"detail":"boom"}' }),
    )
    await page.goto('/my')
    await expect(page.getByText('Loading usage…')).toBeVisible()
    await expect(page.getByText('Could not load usage stats. Please try again.')).toBeVisible({ timeout: 20_000 })
  })

  test('empty usage shows both empty states', async ({ page }) => {
    await page.route('**/api/v1/usage/stats', (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ embedding: [], chat: [], total_cost: 0, currency: 'USD' }),
      }),
    )
    await page.goto('/my')
    await expect(page.getByText('No documents ingested yet.')).toBeVisible()
    await expect(page.getByText('No chat usage recorded yet.')).toBeVisible()
    await expect(page.getByText('USD 0.0000')).toBeVisible()
  })
})

test.describe('responsive', () => {
  test.use({ viewport: { width: 390, height: 844 } })

  for (const path of ['/chat', '/documents', '/collections', '/my']) {
    test(`${path} has no horizontal page scroll and the drawer reaches navigation`, async ({ page }) => {
      await page.goto(path)
      await expect(page.getByRole('button', { name: 'Open navigation' })).toBeVisible()
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
      expect(overflow).toBeLessThanOrEqual(0)
      await page.getByRole('button', { name: 'Open navigation' }).click()
      await expect(page.getByRole('link', { name: 'My usage' })).toBeVisible()
      await page.keyboard.press('Escape')
      await expect(page.getByRole('link', { name: 'My usage' })).toBeHidden()
    })
  }
})
