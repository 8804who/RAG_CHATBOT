import fs from 'node:fs'
import path from 'node:path'

import { API_URL, BASE_URL } from './env'

export const AUTH_DIR = path.resolve(__dirname, '..', '.auth')
export const STATE_PATH = path.join(AUTH_DIR, 'state.json')
export const SESSION_PATH = path.join(AUTH_DIR, 'session.json')

export interface StoredSession {
  userId: number
  token: string
}

export function readStoredSession(): StoredSession {
  return JSON.parse(fs.readFileSync(SESSION_PATH, 'utf8')) as StoredSession
}

const cookieFor = (domain: string, token: string, expiresAt: Date) => ({
  name: 'session',
  value: token,
  domain,
  path: '/',
  httpOnly: true,
  secure: false,
  sameSite: 'Lax' as const,
  expires: Math.floor(expiresAt.getTime() / 1000),
})

/** SPA(E2E_BASE_URL) 호스트용 쿠키. */
export function sessionCookie(token: string, expiresAt: Date) {
  return cookieFor(new URL(BASE_URL).hostname, token, expiresAt)
}

/** SPA 호스트 + (다르면) E2E_API_URL 호스트용 쿠키. */
export function sessionCookies(token: string, expiresAt: Date) {
  const hosts = new Set([new URL(BASE_URL).hostname, new URL(API_URL).hostname])
  return [...hosts].map((d) => cookieFor(d, token, expiresAt))
}
