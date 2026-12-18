import crypto from 'node:crypto'

import type { Page } from '@playwright/test'

import { clearSession, MAIN_USER, seedSession, sessionExists } from '../src/db'
import { sessionCookie } from '../src/session-file'
import { expect, test } from '../src/fixtures'

const ANONYMOUS = { cookies: [], origins: [] }
const PROTECTED = ['/chat', '/documents', '/collections', '/my']
const mainNav = (page: Page) => page.getByRole('navigation', { name: 'Main' })

test.describe('logged in (seeded session)', () => {
  test('shows the app shell with the signed-in user', async ({ page }) => {
    await page.goto('/chat')
    await expect(page.getByRole('heading', { name: 'Chat', level: 1 })).toBeVisible()
    await expect(page.getByText(MAIN_USER.email)).toBeVisible()
  })

  test('/login redirects to /chat when already signed in', async ({ page }) => {
    await page.goto('/login')
    await expect(page).toHaveURL(/\/chat$/)
  })

  test('unknown path falls back to /chat', async ({ page }) => {
    await page.goto('/no-such-page')
    await expect(page).toHaveURL(/\/chat$/)
  })

  test('sidebar navigation reaches every page', async ({ page }) => {
    await page.goto('/chat')
    for (const [label, heading] of [
      ['Documents', 'Documents'],
      ['Collections', 'Collections'],
      ['My usage', 'My usage'],
      ['Chat', 'Chat'],
    ] as const) {
      await mainNav(page).getByRole('link', { name: label, exact: true }).click()
      await expect(page.getByRole('heading', { name: heading, level: 1 })).toBeVisible()
    }
  })
})

test.describe('not logged in', () => {
  test.use({ storageState: ANONYMOUS })

  for (const path of PROTECTED) {
    test(`${path} redirects to /login`, async ({ page }) => {
      await page.goto(path)
      await expect(page).toHaveURL(/\/login$/)
      await expect(page.getByRole('button', { name: /Continue with Google/ })).toBeVisible()
    })
  }

  test('API answers 401 without a cookie', async ({ request }) => {
    const res = await request.get('/api/v1/auth/me')
    expect(res.status()).toBe(401)
  })

  test('a random (unknown) session cookie is rejected and redirects to /login', async ({ page, context }) => {
    await context.addCookies([sessionCookie(crypto.randomUUID(), new Date(Date.now() + 3_600_000))])
    const me = await page.request.get('/api/v1/auth/me')
    expect(me.status()).toBe(401)
    await page.goto('/collections')
    await expect(page).toHaveURL(/\/login$/)
  })

  test('a revoked session is rejected on the next request', async ({ page, context }) => {
    const s = await seedSession(MAIN_USER)
    try {
      await context.addCookies([sessionCookie(s.token, new Date(Date.now() + 3_600_000))])
      // Valid right now...
      expect((await page.request.get('/api/v1/auth/me')).status()).toBe(200)
      // ...and rejected once the row is gone (revocation/expiry server-side).
      await clearSession(s.token)
      expect((await page.request.get('/api/v1/auth/me')).status()).toBe(401)
      await page.goto('/my')
      await expect(page).toHaveURL(/\/login$/)
    } finally {
      await clearSession(s.token)
    }
  })

  test('login page offers the Google button', async ({ page }) => {
    await page.goto('/login')
    await expect(page.getByRole('heading', { name: 'RAG Chatbot' })).toBeVisible()
    await expect(page.getByRole('button', { name: /Continue with Google/ })).toBeEnabled()
  })
})

test.describe('logout', () => {
  // Own session: logging out revokes the token, which must not kill the
  // session shared by the other specs.
  test.use({ storageState: ANONYMOUS })

  test('Sign out clears the session and returns to /login', async ({ page, context }) => {
    const s = await seedSession(MAIN_USER)
    try {
      await context.addCookies([sessionCookie(s.token, s.expiresAt)])
      await page.goto('/chat')
      await expect(page.getByText(MAIN_USER.email)).toBeVisible()

      const logout = page.waitForResponse((r) => r.url().includes('/auth/google/logout'))
      await page.getByRole('button', { name: 'Sign out' }).click()
      expect((await logout).status()).toBe(204)

      await expect(page).toHaveURL(/\/login$/)
      expect(await sessionExists(s.token)).toBe(false)
      expect((await context.cookies()).some((c) => c.name === 'session' && c.value === s.token)).toBe(false)

      await page.reload()
      await expect(page).toHaveURL(/\/login$/)
      await page.goto('/documents')
      await expect(page).toHaveURL(/\/login$/)
    } finally {
      await clearSession(s.token)
    }
  })

  test('mid-session 401 on a data call surfaces an error, not a blank page', async ({ page, context }) => {
    const s = await seedSession(MAIN_USER)
    try {
      await context.addCookies([sessionCookie(s.token, s.expiresAt)])
      await page.goto('/chat')
      await expect(page.getByText(MAIN_USER.email)).toBeVisible()
      await clearSession(s.token)
      // Scoped: on an empty catalog the chat page also shows a "Collections" hint link.
      await mainNav(page).getByRole('link', { name: 'Collections', exact: true }).click()
      // react-query retries a failing GET 3x (~7s backoff) before the error state.
      await expect(page.getByText('Could not load collections.')).toBeVisible({ timeout: 20_000 })
    } finally {
      await clearSession(s.token)
    }
  })
})
