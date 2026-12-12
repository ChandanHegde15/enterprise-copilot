import path from 'node:path'

import { defineConfig } from '@playwright/test'

/**
 * End-to-end tests against the real backend, in the installed Chrome (no browser download).
 *
 * Needs: `docker compose up -d` (Postgres + Qdrant), the search models in MODEL_CACHE_DIR and,
 * for the "live" project, an Ollama server with qwen3:4b (default http://127.0.0.1:11435/v1;
 * override with E2E_LLM_BASE_URL). Servers already running on these ports are reused.
 *
 * - live: API on :8000 with the model, Vite on :5173.
 * - fallback: a second API on :8001 with LLM_ENABLED=false, Vite on :5174 pointing at it.
 *
 * Run: `npm run e2e` (local only; CI has no models).
 */
const backend = path.resolve(import.meta.dirname, '../backend')
const uvicorn = path.join(backend, '.venv', process.platform === 'win32' ? 'Scripts/uvicorn.exe' : 'bin/uvicorn')
const api = (port: number) => `"${uvicorn}" app.main:create_app --factory --host 127.0.0.1 --port ${port}`

export default defineConfig({
  testDir: './e2e',
  timeout: 240_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [['list']],
  outputDir: './test-results',
  use: {
    channel: 'chrome',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    viewport: { width: 1400, height: 900 },
  },
  projects: [
    { name: 'live', testMatch: /live\.spec\.ts/, use: { baseURL: 'http://127.0.0.1:5173' } },
    { name: 'fallback', testMatch: /(fallback|own-model)\.spec\.ts/, use: { baseURL: 'http://127.0.0.1:5174' } },
    // README screenshots (`npm run screenshots`), not part of `npm run e2e`.
    { name: 'screenshots', testMatch: /screenshots\.spec\.ts/, use: { baseURL: 'http://127.0.0.1:5173' } },
  ],
  webServer: [
    {
      command: api(8000),
      cwd: backend,
      url: 'http://127.0.0.1:8000/health',
      reuseExistingServer: true,
      timeout: 120_000,
      env: { LLM_BASE_URL: process.env.E2E_LLM_BASE_URL ?? 'http://127.0.0.1:11435/v1' },
    },
    {
      command: api(8001),
      cwd: backend,
      url: 'http://127.0.0.1:8001/health',
      reuseExistingServer: true,
      timeout: 120_000,
      env: { LLM_ENABLED: 'false' },
    },
    {
      command: 'npx vite --port 5173',
      url: 'http://127.0.0.1:5173',
      reuseExistingServer: true,
    },
    {
      command: 'npx vite --port 5174 --bypass-lock',
      url: 'http://127.0.0.1:5174',
      reuseExistingServer: true,
      env: { API_TARGET: 'http://127.0.0.1:8001' },
    },
  ],
})
