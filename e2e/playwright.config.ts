import path from 'node:path'

import { defineConfig, devices } from '@playwright/test'

import { BASE_URL, CI } from './src/env'

// UI E2E against the real SPA (:5173) + FastAPI (:8000) + infra + ingest worker.
// Only OpenAI/Langfuse/Tavily are mocked (e2e/mock). Start order: see README.
// No `webServer` block on purpose: five processes with env overrides are
// started by hand, and silently spawning them here would hide missing infra.
export default defineConfig({
  testDir: './tests',
  // Serial: one seeded user/session, one ingest worker, one mock LLM.
  fullyParallel: false,
  workers: 1,
  forbidOnly: CI,
  retries: CI ? 1 : 0,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  globalSetup: './src/global-setup.ts',
  globalTeardown: './src/global-teardown.ts',
  reporter: [['list'], ['html', { open: 'never' }]],
  use: {
    baseURL: BASE_URL,
    storageState: path.resolve(__dirname, '.auth', 'state.json'),
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
})
