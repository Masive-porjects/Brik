import { defineConfig, devices } from '@playwright/test';

// E2E_BASE_URL points the suite at a deployed Studio (e.g. the develop
// preview) instead of a local dev server, which is then not started.
const BASE_URL = process.env.E2E_BASE_URL;

export default defineConfig({
  testDir: './tests',
  timeout: 30_000,
  expect: { timeout: 10_000 },
  fullyParallel: true,
  workers: 1,
  retries: process.env.CI ? 2 : 0,
  reporter: [['html', { open: 'never' }], ['list']],

  use: {
    baseURL: BASE_URL ?? 'http://localhost:3000',
    trace: 'retain-on-failure',
    video: 'retain-on-failure',
    launchOptions: {
      args: [
        '--autoplay-policy=no-user-gesture-required',
        '--allow-file-access-from-files',
        '--mute-audio',
      ],
    },
  },

  projects: [
    { name: 'chromium', use: { ...devices['Desktop Chrome'] }, testIgnore: /mobile.spec/ },
    // Bloque 5B (R3): phones on WebKit. The Chromium-only launch flags above
    // are cleared: WebKit rejects them.
    {
      name: 'iphone-15',
      use: { ...devices['iPhone 15'], launchOptions: { args: [] } },
      testMatch: /mobile.spec/,
    },
    {
      name: 'iphone-se',
      use: { ...devices['iPhone SE'], launchOptions: { args: [] } },
      testMatch: /mobile.spec/,
    },
  ],

  webServer: BASE_URL ? undefined : [
    {
      command: 'npm run dev --workspace=apps/studio',
      url: 'http://localhost:3000',
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
    },
  ],
});