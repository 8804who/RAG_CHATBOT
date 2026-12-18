import type { Page } from '@playwright/test'

import { getCollectionMeta } from '../src/db'
import { EMBED_MODEL, expect, test, uniqueName } from '../src/fixtures'

// react-query retries a failing GET 3x (~7s of backoff) before showing the error.
const ERROR_STATE = { timeout: 20_000 }

function row(page: Page, name: string) {
  return page.getByRole('listitem').filter({ hasText: name })
}

async function fillAndCreate(page: Page, name: string): Promise<void> {
  await page.getByLabel('Collection name').fill(name)
  await page.getByLabel('Embedding model').selectOption(EMBED_MODEL)
  await page.getByRole('button', { name: 'Create collection' }).click()
}

test.describe('collections: create', () => {
  test('creates a collection with the chosen model and shows it in the list', async ({ page, api }) => {
    const name = uniqueName('create')
    await page.goto('/collections')
    await expect(page.getByRole('heading', { name: 'Existing collections' })).toBeVisible()

    await page.getByLabel('Description (optional)').fill('E2E description')
    await page.getByLabel('Embedding model').selectOption(EMBED_MODEL)
    await expect(page.getByText(/vector dimension \(1536\)/)).toBeVisible()

    const created = page.waitForResponse(
      (r) => r.url().endsWith('/api/v1/collections') && r.request().method() === 'POST',
    )
    await page.getByLabel('Collection name').fill(name)
    await page.getByRole('button', { name: 'Create collection' }).click()
    expect((await created).status()).toBe(201)

    await expect(row(page, name)).toBeVisible()
    // Cross-layer: Postgres holds the pinned model + dimension + description.
    const meta = await getCollectionMeta(name)
    expect(meta).toMatchObject({ embedding_model: EMBED_MODEL, dimension: 1536, description: 'E2E description' })
    // ...and the API detail agrees with what the form sent.
    const detail = await (await api.request.get(`/api/v1/collections/${encodeURIComponent(name)}`)).json()
    expect(detail.dense_vectors.dense).toMatchObject({ size: 1536, distance: 'Cosine' })
    expect(Object.keys(detail.sparse_vectors)).toEqual(['sparse'])

    await api.deleteCollection(name)
  })

  test('without sparse vectors the collection is dense-only', async ({ page, api }) => {
    const name = uniqueName('dense')
    await page.goto('/collections')
    await page.getByLabel('Add sparse vectors (hybrid search)').uncheck()
    await expect(page.getByLabel('Sparse modifier')).toBeHidden()
    await fillAndCreate(page, name)
    await expect(row(page, name)).toBeVisible()
    const detail = await (await api.request.get(`/api/v1/collections/${encodeURIComponent(name)}`)).json()
    expect(detail.sparse_vectors).toEqual({})
    await api.deleteCollection(name)
  })

  test('submit stays disabled for an empty or whitespace-only name', async ({ page }) => {
    await page.goto('/collections')
    const submit = page.getByRole('button', { name: 'Create collection' })
    await expect(submit).toBeDisabled()
    await page.getByLabel('Collection name').fill('   ')
    await expect(submit).toBeDisabled()
    await page.getByLabel('Collection name').fill('x')
    await expect(submit).toBeEnabled()
  })

  test('duplicate name shows a readable conflict message and keeps the input', async ({ page, api }) => {
    const name = await api.createCollection({ label: 'dup' })
    await page.goto('/collections')
    await expect(row(page, name)).toBeVisible()
    await fillAndCreate(page, name)
    await expect(page.getByText('A collection with that name already exists.')).toBeVisible()
    await expect(page.getByLabel('Collection name')).toHaveValue(name)
    await expect(page.getByText(/undefined|\{"detail"/)).toHaveCount(0)
  })

  test('shows progress and blocks double submit while the request is pending', async ({ page, api }) => {
    const name = uniqueName('slowcreate')
    let posts = 0
    await page.route('**/api/v1/collections', async (route) => {
      if (route.request().method() === 'POST') {
        posts += 1
        await new Promise((r) => setTimeout(r, 1_000))
      }
      await route.continue()
    })
    await page.goto('/collections')
    await page.getByLabel('Collection name').fill(name)
    await page.getByLabel('Embedding model').selectOption(EMBED_MODEL)
    const submit = page.getByRole('button', { name: /Create collection|Creating/ })
    await submit.click()
    await expect(page.getByRole('button', { name: 'Creating…' })).toBeDisabled()
    await expect(row(page, name)).toBeVisible()
    expect(posts).toBe(1)
    await api.deleteCollection(name)
  })

  test('a 500 from the server is reported without raw JSON', async ({ page }) => {
    await page.route('**/api/v1/collections', async (route) => {
      if (route.request().method() === 'POST') {
        await route.fulfill({ status: 500, contentType: 'application/json', body: '{"detail":"boom"}' })
      } else await route.continue()
    })
    await page.goto('/collections')
    await fillAndCreate(page, uniqueName('fail'))
    await expect(page.getByText(/Could not create collection/)).toBeVisible()
    await expect(page.getByLabel('Collection name')).not.toHaveValue('')
  })

  test('a 422 from the server explains the dimension problem', async ({ page }) => {
    await page.route('**/api/v1/collections', async (route) => {
      if (route.request().method() === 'POST') {
        await route.fulfill({ status: 422, contentType: 'application/json', body: '{"detail":[{"msg":"bad"}]}' })
      } else await route.continue()
    })
    await page.goto('/collections')
    await fillAndCreate(page, uniqueName('bad'))
    await expect(page.getByText('Invalid collection settings. Check the dimension.')).toBeVisible()
  })
})

test.describe('collections: list states', () => {
  test('empty state', async ({ page }) => {
    await page.route('**/api/v1/collections', (route) =>
      route.request().method() === 'GET'
        ? route.fulfill({ status: 200, contentType: 'application/json', body: '{"collections":[]}' })
        : route.continue(),
    )
    await page.goto('/collections')
    await expect(page.getByText('No collections yet. Create one above to get started.')).toBeVisible()
  })

  test('load failure', async ({ page }) => {
    await page.route('**/api/v1/collections', (route) =>
      route.request().method() === 'GET'
        ? route.fulfill({ status: 500, contentType: 'application/json', body: '{"detail":"boom"}' })
        : route.continue(),
    )
    await page.goto('/collections')
    await expect(page.getByText('Loading collections…')).toBeVisible()
    await expect(page.getByText('Could not load collections.')).toBeVisible(ERROR_STATE)
  })

  test('lists a collection created through the API with the count line', async ({ page, api }) => {
    const name = await api.createCollection({ label: 'listed' })
    await page.goto('/collections')
    await expect(row(page, name)).toBeVisible()
    await expect(page.getByText(/\d+ collections?$/)).toBeVisible()
  })
})

test.describe('collections: edit', () => {
  test('saves storage and optimizer settings', async ({ page, api }) => {
    const name = await api.createCollection({ label: 'edit' })
    await page.goto('/collections')
    const item = row(page, name)
    await item.getByRole('button', { name: 'Edit' }).click()
    await expect(item.getByRole('heading', { name: new RegExp(`Edit .*${name}`) })).toBeVisible()

    const denseDisk = item.getByLabel(/Dense .* stored on disk/)
    await expect(denseDisk).not.toBeChecked()
    await denseDisk.check()
    await item.getByLabel('Indexing threshold').fill('5000')

    const saved = page.waitForResponse((r) => r.request().method() === 'PATCH')
    await item.getByRole('button', { name: 'Save changes' }).click()
    expect((await saved).status()).toBe(200)
    // The form closes on success.
    await expect(item.getByRole('button', { name: 'Edit' })).toBeVisible()
    await expect(item.getByRole('button', { name: 'Save changes' })).toHaveCount(0)

    const detail = await (await api.request.get(`/api/v1/collections/${encodeURIComponent(name)}`)).json()
    expect(detail.dense_vectors.dense.on_disk).toBe(true)
    expect(detail.indexing_threshold).toBe(5000)
  })

  test('Cancel closes the form without saving', async ({ page, api }) => {
    const name = await api.createCollection({ label: 'editcancel' })
    await page.goto('/collections')
    const item = row(page, name)
    await item.getByRole('button', { name: 'Edit' }).click()
    await item.getByLabel(/Dense .* stored on disk/).check()
    await item.getByRole('button', { name: 'Cancel' }).click()
    await expect(item.getByRole('button', { name: 'Save changes' })).toHaveCount(0)
    const detail = await (await api.request.get(`/api/v1/collections/${encodeURIComponent(name)}`)).json()
    expect(detail.dense_vectors.dense.on_disk).toBe(false)
  })

  test('settings that fail to load show an error', async ({ page, api }) => {
    const name = await api.createCollection({ label: 'editfail' })
    await page.goto('/collections')
    await page.route(`**/api/v1/collections/${name}`, (route) =>
      route.request().method() === 'GET' ? route.fulfill({ status: 500, body: '{"detail":"x"}' }) : route.continue(),
    )
    await row(page, name).getByRole('button', { name: 'Edit' }).click()
    await expect(row(page, name).getByText('Could not load settings.')).toBeVisible(ERROR_STATE)
  })

  test('saving a collection deleted elsewhere says it no longer exists', async ({ page, api }) => {
    const name = await api.createCollection({ label: 'editgone' })
    await page.goto('/collections')
    const item = row(page, name)
    await item.getByRole('button', { name: 'Edit' }).click()
    await item.getByLabel(/Dense .* stored on disk/).check()
    await api.deleteCollection(name)
    await item.getByRole('button', { name: 'Save changes' }).click()
    await expect(item.getByText('This collection no longer exists.')).toBeVisible()
  })
})

test.describe('collections: delete', () => {
  test('requires confirmation, then removes the collection', async ({ page, api }) => {
    const name = await api.createCollection({ label: 'del' })
    await page.goto('/collections')
    const item = row(page, name)
    await item.getByRole('button', { name: 'Delete' }).click()
    await expect(item.getByText('Delete?')).toBeVisible()
    await item.getByRole('button', { name: 'Confirm' }).click()
    await expect(row(page, name)).toHaveCount(0)
    expect((await api.request.get(`/api/v1/collections/${encodeURIComponent(name)}`)).status()).toBe(404)
    expect(await getCollectionMeta(name)).toBeNull()
  })

  test('Cancel keeps the collection and returns focus to Delete', async ({ page, api }) => {
    const name = await api.createCollection({ label: 'delcancel' })
    await page.goto('/collections')
    const item = row(page, name)
    await item.getByRole('button', { name: 'Delete' }).click()
    await item.getByRole('button', { name: 'Cancel' }).click()
    await expect(item.getByRole('button', { name: 'Delete' })).toBeFocused()
    await expect(item).toBeVisible()
  })

  test('deleting an already-removed collection reports it', async ({ page, api }) => {
    const name = await api.createCollection({ label: 'delgone' })
    await page.goto('/collections')
    const item = row(page, name)
    await item.getByRole('button', { name: 'Delete' }).click()
    await api.deleteCollection(name)
    await item.getByRole('button', { name: 'Confirm' }).click()
    await expect(item.getByRole('alert')).toContainText('no longer exists')
  })

  test('a server failure on delete keeps the row and shows an alert', async ({ page, api }) => {
    const name = await api.createCollection({ label: 'delfail' })
    await page.goto('/collections')
    await page.route(`**/api/v1/collections/${name}`, (route) =>
      route.request().method() === 'DELETE'
        ? route.fulfill({ status: 500, contentType: 'application/json', body: '{"detail":"boom"}' })
        : route.continue(),
    )
    const item = row(page, name)
    await item.getByRole('button', { name: 'Delete' }).click()
    await item.getByRole('button', { name: 'Confirm' }).click()
    await expect(item.getByRole('alert')).toContainText('Could not delete collection')
    await expect(item).toBeVisible()
  })
})
