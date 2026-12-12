import { defineConfig, devices } from '@playwright/test';

// 默认由本配置启动零依赖 Node 静态服务（scripts/serve.mjs）。
// 若你已自行启动服务，可用 BASE_URL=http://127.0.0.1:8000 npx playwright test 指向它。
const baseURL = process.env.BASE_URL || 'http://127.0.0.1:8123';

export default defineConfig({
  testDir: './tests',
  testMatch: '**/*.spec.mjs',
  timeout: 30_000,
  expect: { timeout: 8_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [
    ['list'],
    ['json', { outputFile: 'tests/results/playwright-results.json' }]
  ],
  use: {
    baseURL,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'off'
  },
  webServer: process.env.BASE_URL
    ? undefined
    : {
        command: 'node scripts/serve.mjs 8123',
        url: 'http://127.0.0.1:8123/',
        reuseExistingServer: true,
        timeout: 15_000
      },
  projects: [
    { name: 'chromium', use: { ...devices['Desktop Chrome'] } }
  ]
});
