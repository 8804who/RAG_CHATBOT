import type { Page } from '@playwright/test'

import { countChatMessages, insertChatFor, OTHER_USER } from '../src/db'
import {
  CHAT_MODEL,
  chatIdFromUrl,
  expect,
  INGEST_TIMEOUT_MS,
  MOCK_ANSWER,
  SAMPLE_DOC,
  sendChat,
  test,
  uniqueName,
} from '../src/fixtures'

const LOG_NAME = 'Conversation'
// The `[e2e:slow]` marker delays the mock answer by 8s.
const SLOW_ANSWER = { timeout: 30_000 }

const log = (page: Page) => page.getByRole('log', { name: LOG_NAME })
// The delete confirm hides the row's link, so rows are addressed by position:
// each test owns the only chat of the user (the api fixture clears the rest).
const firstChatListItem = (page: Page) =>
  page.getByRole('navigation', { name: 'Chats' }).getByRole('listitem').first()
const streamPath = '**/api/v1/chats/*/messages/stream'

interface HistoryBody {
  chat_model: string
  collection_name: string | null
  messages: { role: string; content: string; citations: unknown[] }[]
}

async function history(page: Page, chatId: string): Promise<HistoryBody> {
  const res = await page.request.get(`/api/v1/chats/${encodeURIComponent(chatId)}/messages`)
  expect(res.status()).toBe(200)
  return (await res.json()) as HistoryBody
}

test.describe('chat: new chat and streamed answer', () => {
  test('empty state shows guidance, suggestions fill the input, Send needs text', async ({ page }) => {
    await page.goto('/chat')
    await expect(page.getByRole('heading', { name: 'Ask your knowledge base' })).toBeVisible()
    const box = page.getByRole('textbox', { name: 'Message' })
    const send = page.getByRole('button', { name: 'Send' })
    await expect(send).toBeDisabled()
    await box.fill('   ')
    await expect(send).toBeDisabled()
    await page.getByRole('button', { name: 'What topics do my documents cover?' }).click()
    await expect(box).toHaveValue('What topics do my documents cover?')
    await expect(send).toBeEnabled()
  })

  test('pinned collection: streamed answer, citations, locked pickers, history survives reload', async ({ page, api }) => {
    test.setTimeout(INGEST_TIMEOUT_MS + 60_000)
    const collection = await api.createCollection({ label: 'chatpin' })
    await api.ingestIndexed(collection, `${uniqueName('policy')}.md`, SAMPLE_DOC)

    await page.goto('/chat')
    await page.getByLabel('Collection', { exact: true }).selectOption(collection)
    await expect(page.getByLabel('Chat model')).toHaveValue(CHAT_MODEL)

    const question = '연차는 며칠인가요?'
    const stream = page.waitForResponse((r) => r.url().endsWith('/messages/stream'))
    const t0 = Date.now()
    await sendChat(page, question)

    // Feedback: the question bubble appears immediately and the pickers lock.
    await expect(log(page).getByText(question)).toBeVisible()
    const firstFeedbackMs = Date.now() - t0
    const res = await stream
    expect(res.status()).toBe(200)
    expect(res.headers()['content-type']).toContain('text/event-stream')

    await expect(log(page).getByText(MOCK_ANSWER)).toBeVisible()
    test.info().annotations.push({
      type: 'timing',
      description: `question visible ${firstFeedbackMs}ms, answer complete ${Date.now() - t0}ms`,
    })
    await expect(page.getByText('Thinking…')).toHaveCount(0)

    const chatId = await chatIdFromUrl(page)
    await expect(page.getByText(`${collection} · ${CHAT_MODEL}`)).toBeVisible()
    await expect(page.getByLabel('Collection', { exact: true })).toHaveCount(0)

    // Citations come from real retrieval over the indexed document.
    await expect(log(page).getByText('Sources')).toBeVisible()
    await expect(log(page).getByText('Your documents').first()).toBeVisible()
    await expect(log(page).getByText(collection).first()).toBeVisible()

    // Cross-layer: the server stored both turns, citations on the answer only.
    const stored = await history(page, chatId)
    expect(stored).toMatchObject({ chat_model: CHAT_MODEL, collection_name: collection })
    expect(stored.messages.map((m) => m.role)).toEqual(['user', 'assistant'])
    expect(stored.messages[1].citations.length).toBeGreaterThan(0)

    // Chat list has the new chat; reloading restores the conversation.
    await expect(page.locator(`a[href="/chat/${chatId}"]`)).toBeVisible()
    await page.reload()
    await expect(log(page).getByText(question)).toBeVisible()
    await expect(log(page).getByText(MOCK_ANSWER)).toBeVisible()
    await expect(log(page).getByText('Sources')).toBeVisible()
    await expect(page.getByText(`${collection} · ${CHAT_MODEL}`)).toBeVisible()
  })

  test('"Let the agent choose" creates an unpinned chat and still answers', async ({ page }) => {
    await page.goto('/chat')
    await expect(page.getByLabel('Collection', { exact: true })).toHaveValue('__agent_choose__')
    await sendChat(page, '안녕하세요')
    await expect(log(page).getByText(MOCK_ANSWER)).toBeVisible()
    const chatId = await chatIdFromUrl(page)
    await expect(page.getByText(`Agent chooses · ${CHAT_MODEL}`)).toBeVisible()
    expect((await history(page, chatId)).collection_name).toBeNull()
  })

  test('a long wait shows Thinking with a counter and locks the input', async ({ page }) => {
    await page.goto('/chat')
    await sendChat(page, '[e2e:slow] 느린 질문')
    await expect(page.getByText('Thinking…')).toBeVisible()
    await expect(page.getByRole('textbox', { name: 'Message' })).toBeDisabled()
    await expect(page.getByRole('button', { name: 'Send' })).toBeDisabled()
    await expect(log(page).getByText(MOCK_ANSWER)).toBeVisible(SLOW_ANSWER)
    await expect(page.getByRole('textbox', { name: 'Message' })).toBeEnabled()
    await expect(page.getByRole('textbox', { name: 'Message' })).toBeFocused()
  })

  test('double Enter sends one request only', async ({ page }) => {
    let streams = 0
    page.on('request', (r) => {
      if (r.url().endsWith('/messages/stream')) streams += 1
    })
    await page.goto('/chat')
    const box = page.getByRole('textbox', { name: 'Message' })
    await box.fill('[e2e:slow] once')
    await box.press('Enter')
    await box.press('Enter').catch(() => undefined) // already disabled
    await expect(log(page).getByText(MOCK_ANSWER)).toBeVisible(SLOW_ANSWER)
    expect(streams).toBe(1)
  })

  test('Shift+Enter adds a line instead of sending', async ({ page }) => {
    await page.goto('/chat')
    const box = page.getByRole('textbox', { name: 'Message' })
    await box.fill('line one')
    await box.press('Shift+Enter')
    await box.pressSequentially('line two')
    await expect(box).toHaveValue('line one\nline two')
    await expect(page).toHaveURL(/\/chat$/)
  })

  test('conversation log is a polite live region', async ({ page }) => {
    await page.goto('/chat')
    await expect(log(page)).toHaveAttribute('aria-live', 'polite')
  })
})

test.describe('chat: follow-up, list, navigation', () => {
  test('a follow-up appends to the same chat and persists in order', async ({ page }) => {
    await page.goto('/chat')
    await sendChat(page, '첫 번째 질문')
    await expect(log(page).getByText(MOCK_ANSWER)).toBeVisible()
    const chatId = await chatIdFromUrl(page)
    await sendChat(page, '두 번째 질문')
    await expect(log(page).getByText(MOCK_ANSWER)).toHaveCount(2)
    expect(page.url()).toContain(chatId)
    const stored = await history(page, chatId)
    expect(stored.messages.map((m) => m.role)).toEqual(['user', 'assistant', 'user', 'assistant'])
  })

  test('New chat resets the page; the old chat reopens from the list; Back works', async ({ page, api }) => {
    const chatId = await api.createChat(null)
    const seed = await page.request.post(`/api/v1/chats/${chatId}/messages`, { data: { query: '시드 질문' } })
    expect(seed.status()).toBe(200)

    await page.goto('/chat')
    await page.locator(`a[href="/chat/${chatId}"]`).click()
    await expect(log(page).getByText('시드 질문')).toBeVisible()
    await expect(page.locator(`a[href="/chat/${chatId}"]`)).toHaveAttribute('aria-current', 'page')

    await page.getByRole('button', { name: 'New chat' }).first().click()
    await expect(page).toHaveURL(/\/chat$/)
    await expect(page.getByRole('heading', { name: 'Ask your knowledge base' })).toBeVisible()

    await page.goBack()
    await expect(page).toHaveURL(new RegExp(`/chat/${chatId}$`))
    await expect(log(page).getByText('시드 질문')).toBeVisible()
  })

  test('deleting the open chat asks first, then returns to an empty chat', async ({ page, api }) => {
    const chatId = await api.createChat(null)
    await page.request.post(`/api/v1/chats/${chatId}/messages`, { data: { query: '지울 질문' } })
    await page.goto(`/chat/${chatId}`)
    await expect(log(page).getByText('지울 질문')).toBeVisible()

    await expect(page.getByRole('navigation', { name: 'Chats' }).getByRole('listitem')).toHaveCount(1)
    const item = firstChatListItem(page)
    await item.getByRole('button', { name: /^Delete chat:/ }).click()
    await item.getByRole('button', { name: 'Cancel' }).click()
    await expect(item.getByRole('button', { name: /^Delete chat:/ })).toBeFocused()

    await item.getByRole('button', { name: /^Delete chat:/ }).click()
    await item.getByRole('button', { name: 'Confirm' }).click()
    await expect(page).toHaveURL(/\/chat$/)
    await expect(page.locator(`a[href="/chat/${chatId}"]`)).toHaveCount(0)
    expect((await page.request.get(`/api/v1/chats/${chatId}/messages`)).status()).toBe(404)
  })

  test('chat list load failure offers Retry', async ({ page }) => {
    await page.route('**/api/v1/chats', (route) =>
      route.request().method() === 'GET'
        ? route.fulfill({ status: 500, contentType: 'application/json', body: '{"detail":"boom"}' })
        : route.continue(),
    )
    await page.goto('/chat')
    const nav = page.getByRole('navigation', { name: 'Chats' })
    await expect(nav.getByText("Couldn't load your chats.")).toBeVisible({ timeout: 20_000 })
    await page.unroute('**/api/v1/chats')
    await nav.getByRole('button', { name: 'Retry' }).click()
    await expect(nav.getByText("Couldn't load your chats.")).toBeHidden()
  })
})

test.describe('chat: failures', () => {
  test('LLM 500 shows a readable error, keeps the question, stores nothing, Retry hits the server again', async ({ page }) => {
    let streams = 0
    page.on('request', (r) => {
      if (r.url().endsWith('/messages/stream')) streams += 1
    })
    await page.goto('/chat')
    const question = '[e2e:llm-500] 실패할 질문'
    await sendChat(page, question)
    const alert = page.getByRole('alert')
    await expect(alert).toContainText("Couldn't get an answer right now")
    await expect(alert).not.toContainText(/undefined|Traceback|\{"detail"/)
    // The failed question goes back into the input so it isn't lost.
    await expect(page.getByRole('textbox', { name: 'Message' })).toHaveValue(question)
    await expect(log(page).getByText(MOCK_ANSWER)).toHaveCount(0)

    const chatId = await chatIdFromUrl(page)
    expect(await countChatMessages(chatId)).toBe(0)

    await alert.getByRole('button', { name: 'Retry' }).click()
    await expect.poll(() => streams).toBe(2)
    await expect(page.getByRole('alert')).toContainText("Couldn't get an answer right now")
  })

  test('a cut stream drops the partial answer and offers Retry; nothing is stored', async ({ page }) => {
    await page.goto('/chat')
    await sendChat(page, '[e2e:stream-cut] 끊길 질문')
    await expect(page.getByRole('alert')).toContainText("Couldn't get an answer right now")
    await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible()
    await expect(log(page).getByText(MOCK_ANSWER)).toHaveCount(0)
    expect(await countChatMessages(await chatIdFromUrl(page))).toBe(0)
  })

  test('Retry succeeds once the server recovers', async ({ page }) => {
    let failed = false
    await page.route(streamPath, (route) => {
      if (failed) return route.continue()
      failed = true
      return route.fulfill({ status: 500, contentType: 'application/json', body: '{"detail":"transient"}' })
    })
    await page.goto('/chat')
    await sendChat(page, '일시적 오류 후 재시도')
    await expect(page.getByRole('alert')).toBeVisible()
    await page.getByRole('button', { name: 'Retry' }).click()
    await expect(log(page).getByText(MOCK_ANSWER)).toBeVisible()
    await expect(page.getByRole('alert')).toHaveCount(0)
    const stored = await history(page, await chatIdFromUrl(page))
    expect(stored.messages.map((m) => m.role)).toEqual(['user', 'assistant'])
  })

  test('409 from the server shows the "still answering" message', async ({ page }) => {
    await page.route(streamPath, (route) =>
      route.fulfill({ status: 409, contentType: 'application/json', body: '{"detail":"turn in progress"}' }),
    )
    await page.goto('/chat')
    await sendChat(page, '동시 요청')
    await expect(page.getByRole('alert')).toContainText('Still answering your previous message')
  })

  test('an expired session mid-chat tells the user to sign in again', async ({ page }) => {
    await page.route(streamPath, (route) =>
      route.fulfill({ status: 401, contentType: 'application/json', body: '{"detail":"Invalid or expired session"}' }),
    )
    await page.goto('/chat')
    await sendChat(page, '세션 만료')
    await expect(page.getByRole('alert')).toContainText('Your session has expired')
  })

  test('a real second request during a running turn gets 409, and deleting that chat is refused', async ({ page }) => {
    test.setTimeout(90_000)
    await page.goto('/chat')
    await sendChat(page, '[e2e:slow] 오래 걸리는 질문')
    const chatId = await chatIdFromUrl(page)
    await expect(page.getByText('Thinking…')).toBeVisible()

    const second = await page.request.post(`/api/v1/chats/${chatId}/messages/stream`, {
      data: { query: '끼어들기' },
    })
    expect(second.status()).toBe(409)

    const item = firstChatListItem(page)
    await item.getByRole('button', { name: /^Delete chat:/ }).click()
    await item.getByRole('button', { name: 'Confirm' }).click()
    await expect(item.getByRole('alert')).toContainText('Still answering in this chat')

    // The running turn is unharmed.
    await expect(log(page).getByText(MOCK_ANSWER)).toBeVisible(SLOW_ANSWER)
    expect((await history(page, chatId)).messages).toHaveLength(2)
  })
})

test.describe('chat: unavailable conversations', () => {
  test('an unknown chat id says the conversation is not available and hides the input', async ({ page }) => {
    const res = await page.request.get('/api/v1/chats/does-not-exist/messages')
    expect(res.status()).toBe(404)
    await page.goto('/chat/does-not-exist')
    await expect(page.getByRole('alert')).toContainText("This conversation isn't available")
    await expect(page.getByRole('textbox', { name: 'Message' })).toHaveCount(0)
    await page.getByRole('button', { name: 'New chat' }).first().click()
    await expect(page).toHaveURL(/\/chat$/)
    await expect(page.getByRole('textbox', { name: 'Message' })).toBeVisible()
  })

  test("another user's chat id gets 403 and the same unavailable screen", async ({ page }) => {
    const foreignId = `e2e-foreign-${Date.now().toString(36)}`
    await insertChatFor(OTHER_USER, foreignId)
    expect((await page.request.get(`/api/v1/chats/${foreignId}/messages`)).status()).toBe(403)
    await page.goto(`/chat/${foreignId}`)
    await expect(page.getByRole('alert')).toContainText("This conversation isn't available")
    await expect(page.getByRole('textbox', { name: 'Message' })).toHaveCount(0)
    // It must not leak into this user's chat list either.
    await expect(page.locator(`a[href="/chat/${foreignId}"]`)).toHaveCount(0)
    expect((await page.request.delete(`/api/v1/chats/${foreignId}`)).status()).toBe(403)
  })

  test('history that fails to load offers Retry', async ({ page, api }) => {
    const chatId = await api.createChat(null)
    let failures = 0
    await page.route(`**/api/v1/chats/${chatId}/messages`, (route) => {
      if (route.request().method() === 'GET' && failures < 3) {
        failures += 1
        return route.fulfill({ status: 500, contentType: 'application/json', body: '{"detail":"boom"}' })
      }
      return route.continue()
    })
    await page.goto(`/chat/${chatId}`)
    await expect(page.getByRole('alert')).toContainText("Couldn't load this conversation", { timeout: 20_000 })
    await page.getByRole('button', { name: 'Retry' }).click()
    await expect(page.getByRole('alert')).toHaveCount(0)
    await expect(page.getByRole('textbox', { name: 'Message' })).toBeEnabled()
  })
})

test.describe('chat: mobile', () => {
  test.use({ viewport: { width: 390, height: 844 } })

  test('chat list opens as an overlay and the page does not scroll sideways', async ({ page, api }) => {
    const chatId = await api.createChat(null)
    await page.request.post(`/api/v1/chats/${chatId}/messages`, { data: { query: '모바일 질문' } })
    await page.goto('/chat')
    await page.getByRole('button', { name: 'Chats', exact: true }).click()
    await expect(page.getByRole('dialog', { name: 'Chats' })).toBeVisible()
    await page.locator(`a[href="/chat/${chatId}"]`).click()
    await expect(log(page).getByText('모바일 질문')).toBeVisible()
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
    expect(overflow).toBeLessThanOrEqual(0)
  })
})
