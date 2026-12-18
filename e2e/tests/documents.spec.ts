import type { Page } from '@playwright/test'

import { getDocumentRow } from '../src/db'
import { expect, INGEST_TIMEOUT_MS, SAMPLE_DOC, test, uniqueName } from '../src/fixtures'

// Ingest goes UI -> API -> Kafka -> parser/embed/index workers -> Qdrant.
const INGEST_TEST_TIMEOUT = INGEST_TIMEOUT_MS + 30_000
const ERROR_STATE = { timeout: 20_000 }

async function openDocuments(page: Page, collection: string): Promise<void> {
  await page.goto('/documents')
  await page.getByLabel('Collection', { exact: true }).selectOption(collection)
  await expect(page.getByRole('heading', { name: collection })).toBeVisible()
}

async function pickFile(page: Page, name: string, content: string | Buffer): Promise<void> {
  await page.locator('input[type=file]').setInputFiles({
    name,
    mimeType: 'text/plain',
    buffer: Buffer.isBuffer(content) ? content : Buffer.from(content),
  })
}

const progress = (page: Page, filename: string) => page.getByRole('status').filter({ hasText: filename })
// Anchor on the Expand/Collapse button: it stays while Delete is swapped for Confirm/Cancel,
// and it keeps upload-error <li>s that mention the filename out of the match.
const docRow = (page: Page, filename: string) =>
  page
    .getByRole('listitem')
    .filter({ hasText: filename })
    .filter({ has: page.getByRole('button', { name: new RegExp(`^(Expand|Collapse) ${escapeRegExp(filename)}$`) }) })

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

test.describe('documents: upload and ingest', () => {
  test('file upload progresses to Indexed; chunks are viewable; delete removes it', async ({ page, api }) => {
    test.setTimeout(INGEST_TEST_TIMEOUT)
    const collection = await api.createCollection({ label: 'docs' })
    const filename = `${uniqueName('policy')}.md`
    await openDocuments(page, collection)
    await expect(page.getByText('No documents yet. Upload one above to get started.')).toBeVisible()

    const accepted = page.waitForResponse(
      (r) => r.url().includes(`/collections/${collection}/documents`) && r.request().method() === 'POST',
    )
    await pickFile(page, filename, SAMPLE_DOC)
    expect((await accepted).status()).toBe(202)
    await expect(progress(page, filename)).toBeVisible()
    await expect(progress(page, filename)).toContainText('Indexed', { timeout: INGEST_TIMEOUT_MS })
    await expect(progress(page, filename).getByRole('progressbar')).toHaveCount(0)

    // Cross-layer: Postgres agrees, the list shows the chunk count, Points > 0.
    const dbRow = await getDocumentRow(collection, filename)
    expect(dbRow?.status).toBe('INDEXED')
    const item = docRow(page, filename)
    await expect(item).toContainText(/[1-9]\d* chunks?/)
    await expect(page.getByText('Points', { exact: true }).locator('xpath=following-sibling::p')).not.toHaveText('0')

    await item.getByRole('button', { name: `Expand ${filename}` }).click()
    await expect(item.getByText('Chunk #0')).toBeVisible()
    await expect(item.getByText(/연차/).first()).toBeVisible()
    await item.getByRole('button', { name: `Collapse ${filename}` }).click()
    await expect(item.getByText('Chunk #0')).toBeHidden()

    await item.getByRole('button', { name: `Delete ${filename}` }).click()
    await item.getByRole('button', { name: 'Confirm' }).click()
    await expect(docRow(page, filename)).toHaveCount(0)
    const list = await (await api.request.get(`/api/v1/collections/${encodeURIComponent(collection)}/documents`)).json()
    expect(JSON.stringify(list)).not.toContain(filename)
  })

  test('pasted text with a title is ingested', async ({ page, api }) => {
    test.setTimeout(INGEST_TEST_TIMEOUT)
    const collection = await api.createCollection({ label: 'paste' })
    const title = `${uniqueName('note')}.md`
    await openDocuments(page, collection)
    await page.getByRole('button', { name: 'or paste text instead' }).click()
    const add = page.getByRole('button', { name: 'Add document' })
    await expect(add).toBeDisabled()
    await page.getByLabel('Title (optional)').fill(title)
    await page.getByLabel('Document text').fill(SAMPLE_DOC)
    await add.click()
    await expect(progress(page, title)).toContainText('Indexed', { timeout: INGEST_TIMEOUT_MS })
    await expect(docRow(page, title)).toBeVisible()
    // The paste form closes and resets after submit.
    await expect(page.getByLabel('Document text')).toHaveCount(0)
  })

  test('pasted text without a title is named pasted-text.txt', async ({ page, api }) => {
    test.setTimeout(INGEST_TEST_TIMEOUT)
    const collection = await api.createCollection({ label: 'pastenotitle' })
    await openDocuments(page, collection)
    await page.getByRole('button', { name: 'or paste text instead' }).click()
    await page.getByLabel('Document text').fill(SAMPLE_DOC)
    await page.getByRole('button', { name: 'Add document' }).click()
    await expect(progress(page, 'pasted-text.txt')).toContainText('Indexed', { timeout: INGEST_TIMEOUT_MS })
  })

  test('whitespace-only pasted text cannot be submitted', async ({ page, api }) => {
    const collection = await api.createCollection({ label: 'pasteblank' })
    await openDocuments(page, collection)
    await page.getByRole('button', { name: 'or paste text instead' }).click()
    await page.getByLabel('Document text').fill('   \n  ')
    await expect(page.getByRole('button', { name: 'Add document' })).toBeDisabled()
    await page.getByRole('button', { name: 'Cancel' }).click()
    await expect(page.getByRole('button', { name: 'or paste text instead' })).toBeVisible()
  })

  test('reloading right after an upload still ends with the document indexed', async ({ page, api }) => {
    test.setTimeout(INGEST_TEST_TIMEOUT)
    const collection = await api.createCollection({ label: 'reload' })
    const filename = `${uniqueName('reload')}.md`
    await openDocuments(page, collection)
    const accepted = page.waitForResponse(
      (r) => r.url().includes('/documents') && r.request().method() === 'POST',
    )
    await pickFile(page, filename, SAMPLE_DOC)
    await accepted
    await page.reload()
    await page.getByLabel('Collection', { exact: true }).selectOption(collection)
    // Progress items are page-local, so the document list is the source of truth.
    await expect
      .poll(
        async () => {
          await page.reload()
          await page.getByLabel('Collection', { exact: true }).selectOption(collection)
          return (await docRow(page, filename).textContent({ timeout: 5_000 }).catch(() => '')) ?? ''
        },
        { timeout: INGEST_TIMEOUT_MS },
      )
      .toMatch(/[1-9]\d* chunks?/)
  })

  test('delete can be cancelled', async ({ page, api }) => {
    test.setTimeout(INGEST_TEST_TIMEOUT)
    const collection = await api.createCollection({ label: 'delcancel' })
    const filename = `${uniqueName('keep')}.md`
    await api.ingestIndexed(collection, filename, SAMPLE_DOC)
    await openDocuments(page, collection)
    const item = docRow(page, filename)
    await item.getByRole('button', { name: `Delete ${filename}` }).click()
    await item.getByRole('button', { name: 'Cancel' }).click()
    await expect(item.getByRole('button', { name: `Delete ${filename}` })).toBeFocused()
    await expect(item).toBeVisible()
  })

  test('a failed delete keeps the row and says so', async ({ page, api }) => {
    test.setTimeout(INGEST_TEST_TIMEOUT)
    const collection = await api.createCollection({ label: 'delfail' })
    const filename = `${uniqueName('stuck')}.md`
    await api.ingestIndexed(collection, filename, SAMPLE_DOC)
    await openDocuments(page, collection)
    await page.route(/\/documents\/[^/]+$/, (route) =>
      route.request().method() === 'DELETE'
        ? route.fulfill({ status: 500, contentType: 'application/json', body: '{"detail":"boom"}' })
        : route.continue(),
    )
    const item = docRow(page, filename)
    await item.getByRole('button', { name: `Delete ${filename}` }).click()
    await item.getByRole('button', { name: 'Confirm' }).click()
    await expect(item.getByRole('alert')).toContainText(`Could not delete ${filename}`)
    await expect(item).toBeVisible()
  })
})

test.describe('documents: rejected input', () => {
  test('a non-text file type is rejected client-side with a clear message', async ({ page, api }) => {
    const collection = await api.createCollection({ label: 'badtype' })
    await openDocuments(page, collection)
    let posts = 0
    page.on('request', (r) => {
      if (r.method() === 'POST' && r.url().includes('/documents')) posts += 1
    })
    await pickFile(page, 'report.pdf', '%PDF-1.4')
    await expect(page.getByRole('alert')).toContainText('report.pdf is not a .md / .markdown / .txt file')
    expect(posts).toBe(0)
  })

  test('an empty file is rejected', async ({ page, api }) => {
    const collection = await api.createCollection({ label: 'empty' })
    await openDocuments(page, collection)
    await pickFile(page, 'empty.md', '  \n ')
    await expect(page.getByRole('alert')).toContainText('empty.md is empty or unreadable')
    await expect(page.getByRole('list', { name: 'Uploads' })).toHaveCount(0)
  })

  test('a file over 5 MB is rejected before any upload', async ({ page, api }) => {
    const collection = await api.createCollection({ label: 'big' })
    await openDocuments(page, collection)
    await pickFile(page, 'huge.txt', Buffer.alloc(5 * 1024 * 1024 + 1, 'a'))
    await expect(page.getByRole('alert')).toContainText('huge.txt is larger than')
  })

  test('a mixed pick uploads the good file and lists the bad one', async ({ page, api }) => {
    test.setTimeout(INGEST_TEST_TIMEOUT)
    const collection = await api.createCollection({ label: 'mixed' })
    const good = `${uniqueName('good')}.md`
    await openDocuments(page, collection)
    await page.locator('input[type=file]').setInputFiles([
      { name: good, mimeType: 'text/markdown', buffer: Buffer.from(SAMPLE_DOC) },
      { name: 'notes.docx', mimeType: 'application/octet-stream', buffer: Buffer.from('x') },
    ])
    await expect(page.getByRole('alert')).toContainText('notes.docx is not a')
    await expect(progress(page, good)).toContainText('Indexed', { timeout: INGEST_TIMEOUT_MS })
  })
})

test.describe('documents: failures', () => {
  test('an embedding failure ends as Failed with the reason shown', async ({ page, api }) => {
    test.setTimeout(INGEST_TEST_TIMEOUT)
    const collection = await api.createCollection({ label: 'embedfail' })
    const filename = `${uniqueName('bad')}.md`
    await openDocuments(page, collection)
    await pickFile(page, filename, `${SAMPLE_DOC}\n\n[e2e:embed-fail]`)
    await expect(progress(page, filename)).toContainText('Failed', { timeout: INGEST_TIMEOUT_MS })
    await expect(progress(page, filename).getByRole('progressbar')).toHaveCount(0)
    const dbRow = await getDocumentRow(collection, filename)
    expect(dbRow?.status).toBe('FAILED')
    await expect(page.getByText(/undefined|Traceback/)).toHaveCount(0)
  })

  test('upload request failing with 500 shows a retryable message', async ({ page, api }) => {
    const collection = await api.createCollection({ label: 'up500' })
    await openDocuments(page, collection)
    await page.route(/\/documents$/, (route) =>
      route.request().method() === 'POST'
        ? route.fulfill({ status: 500, contentType: 'application/json', body: '{"detail":"boom"}' })
        : route.continue(),
    )
    await pickFile(page, 'a.md', SAMPLE_DOC)
    await expect(progress(page, 'a.md')).toContainText('Upload failed')
    await expect(progress(page, 'a.md')).toContainText('Try again')
  })

  test('uploading into a collection deleted meanwhile explains it', async ({ page, api }) => {
    const collection = await api.createCollection({ label: 'upgone' })
    await openDocuments(page, collection)
    await api.deleteCollection(collection)
    await pickFile(page, 'a.md', SAMPLE_DOC)
    await expect(progress(page, 'a.md')).toContainText('Collection not found. Pick another collection.')
  })

  test('a failing status poll offers Retry and recovers', async ({ page, api }) => {
    test.setTimeout(INGEST_TEST_TIMEOUT)
    const collection = await api.createCollection({ label: 'pollfail' })
    const filename = `${uniqueName('poll')}.md`
    await openDocuments(page, collection)
    await page.route(/\/status$/, (route) =>
      route.fulfill({ status: 500, contentType: 'application/json', body: '{"detail":"boom"}' }),
    )
    await pickFile(page, filename, SAMPLE_DOC)
    await expect(progress(page, filename)).toContainText('Could not check progress', ERROR_STATE)
    await page.unroute(/\/status$/)
    await progress(page, filename).getByRole('button', { name: 'Retry' }).click()
    await expect(progress(page, filename)).toContainText('Indexed', { timeout: INGEST_TIMEOUT_MS })
  })
})

test.describe('documents: collection picker', () => {
  test('no collections: picker is disabled and says what to do', async ({ page }) => {
    await page.route('**/api/v1/collections', (route) =>
      route.request().method() === 'GET'
        ? route.fulfill({ status: 200, contentType: 'application/json', body: '{"collections":[]}' })
        : route.continue(),
    )
    await page.goto('/documents')
    const select = page.getByLabel('Collection', { exact: true })
    await expect(select).toBeDisabled()
    await expect(select).toContainText('No collections — create one first')
    await expect(page.getByRole('button', { name: 'Browse files' })).toHaveCount(0)
  })

  test('switching collections shows each collection\'s own documents', async ({ page, api }) => {
    test.setTimeout(INGEST_TEST_TIMEOUT)
    const withDoc = await api.createCollection({ label: 'has' })
    const empty = await api.createCollection({ label: 'none' })
    const filename = `${uniqueName('only-here')}.md`
    await api.ingestIndexed(withDoc, filename, SAMPLE_DOC)
    await openDocuments(page, withDoc)
    await expect(docRow(page, filename)).toBeVisible()
    await page.getByLabel('Collection', { exact: true }).selectOption(empty)
    await expect(page.getByRole('heading', { name: empty })).toBeVisible()
    await expect(page.getByText('No documents yet. Upload one above to get started.')).toBeVisible()
    await expect(docRow(page, filename)).toHaveCount(0)
  })

  test('collection details panel shows the pinned embedding model', async ({ page, api }) => {
    const collection = await api.createCollection({ label: 'panel' })
    await openDocuments(page, collection)
    await expect(page.getByText('text-embedding-3-small').first()).toBeVisible()
    await expect(page.getByText('1536d · Cosine')).toBeVisible()
  })
})
