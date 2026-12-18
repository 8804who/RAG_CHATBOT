import crypto from 'node:crypto'

import { Pool } from 'pg'

// Bypasses Google OAuth: Playwright can't complete a real consent screen, so we
// seed users + google_sessions rows (the tables the OAuth callback writes) and
// send the token as the `session` cookie. Same approach as eval/src/db.ts.
export const MAIN_USER = { sub: 'rag-e2e-main', email: 'rag-e2e@playwright.local', name: 'E2E Main' }
export const OTHER_USER = { sub: 'rag-e2e-other', email: 'rag-e2e-other@playwright.local', name: 'E2E Other' }

const SESSION_TTL_MS = 60 * 60 * 1000

export interface SeededSession {
  userId: number
  token: string
  expiresAt: Date
}

let pool: Pool | null = null

function getPool(): Pool {
  if (!pool) {
    pool = new Pool({
      host: process.env.POSTGRES_HOST ?? 'localhost',
      port: Number(process.env.POSTGRES_PORT ?? 5432),
      user: process.env.POSTGRES_USER,
      password: process.env.POSTGRES_PASSWORD,
      database: process.env.POSTGRES_DB,
    })
  }
  return pool
}

export async function seedSession(user: typeof MAIN_USER): Promise<SeededSession> {
  const db = getPool()
  const res = await db.query<{ id: number }>(
    `INSERT INTO users (google_sub, email, name, picture)
     VALUES ($1, $2, $3, NULL)
     ON CONFLICT (google_sub) DO UPDATE SET email = EXCLUDED.email
     RETURNING id`,
    [user.sub, user.email, user.name],
  )
  const userId = res.rows[0].id
  const token = crypto.randomUUID()
  const expiresAt = new Date(Date.now() + SESSION_TTL_MS)
  await db.query(
    `INSERT INTO google_sessions (token, user_id, expires_at) VALUES ($1, $2, $3)`,
    [token, userId, expiresAt],
  )
  return { userId, token, expiresAt }
}

export async function sessionExists(token: string): Promise<boolean> {
  const res = await getPool().query(`SELECT 1 FROM google_sessions WHERE token = $1`, [token])
  return res.rowCount === 1
}

export async function clearSession(token: string): Promise<void> {
  await getPool().query(`DELETE FROM google_sessions WHERE token = $1`, [token])
}

/** Removes every session of the two E2E users (teardown safety net). */
export async function clearAllE2eSessions(): Promise<void> {
  await getPool().query(
    `DELETE FROM google_sessions WHERE user_id IN (SELECT id FROM users WHERE google_sub = ANY($1))`,
    [[MAIN_USER.sub, OTHER_USER.sub]],
  )
}

/** Deletes all chats owned by the E2E users (messages cascade) and their logs. */
export async function clearE2eChats(): Promise<void> {
  const db = getPool()
  const ids = await db.query<{ id: string }>(
    `SELECT c.id FROM chats c JOIN users u ON u.id = c.owner_id WHERE u.google_sub = ANY($1)`,
    [[MAIN_USER.sub, OTHER_USER.sub]],
  )
  const chatIds = ids.rows.map((r) => r.id)
  if (chatIds.length === 0) return
  await db.query(`DELETE FROM chats WHERE id = ANY($1)`, [chatIds])
}

/** A chat owned by another user: our session must get 403 on it. */
export async function insertChatFor(
  user: typeof MAIN_USER,
  chatId: string,
  chatModel = 'gpt-4o-mini',
): Promise<void> {
  const owner = await getPool().query<{ id: number }>(`SELECT id FROM users WHERE google_sub = $1`, [user.sub])
  await getPool().query(`INSERT INTO chats (id, chat_model, owner_id) VALUES ($1, $2, $3)`, [
    chatId,
    chatModel,
    owner.rows[0].id,
  ])
}

export async function getCollectionMeta(
  name: string,
): Promise<{ embedding_model: string; dimension: number; description: string | null } | null> {
  const res = await getPool().query<{ embedding_model: string; dimension: number; description: string | null }>(
    `SELECT embedding_model, dimension, description FROM collection_meta WHERE collection_name = $1`,
    [name],
  )
  return res.rows[0] ?? null
}

export async function getDocumentRow(
  collection: string,
  filename: string,
): Promise<{ document_id: string; status: string } | null> {
  const res = await getPool().query<{ document_id: string; status: string }>(
    `SELECT document_id, status FROM document_progress_status
     WHERE collection_name = $1 AND filename = $2 ORDER BY id DESC LIMIT 1`,
    [collection, filename],
  )
  return res.rows[0] ?? null
}

export async function countChatMessages(chatId: string): Promise<number> {
  const res = await getPool().query<{ n: string }>(
    `SELECT count(*) AS n FROM chat_messages WHERE chat_id = $1`,
    [chatId],
  )
  return Number(res.rows[0].n)
}

export async function closeDb(): Promise<void> {
  if (pool) {
    await pool.end()
    pool = null
  }
}
