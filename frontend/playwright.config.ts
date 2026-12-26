import { defineConfig } from '@playwright/test';

// Smoke test against a running app: start it first with `start.bat prod` (API + dashboard on port 8000).
// Uses the installed Microsoft Edge, so no browser download is needed.
export default defineConfig({
  testDir: './e2e',
  timeout: 60_000,
  use: {
    baseURL: process.env.E2E_BASE_URL ?? 'http://127.0.0.1:8000',
    channel: 'msedge',
  },
});
