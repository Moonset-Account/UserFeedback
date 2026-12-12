import { defineConfig } from '@playwright/test';

// 仅在已安装 @playwright/test 时使用：npm run test:pw
// 零依赖的 CDP 核验套件是 npm test（tests/verify.mjs），不依赖本配置。
const PORT = process.env.PLAYWRIGHT_PORT || '8123';

export default defineConfig({
  testDir: './tests',
  testMatch: /cover\.spec\.mjs/,
  timeout: 30_000,
  expect: { timeout: 8_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list'], ['html', { open: 'never', outputDir: 'tests/playwright-report' }]],
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    viewport: { width: 1280, height: 900 },
    deviceScaleFactor: 1,
    actionTimeout: 8_000,
    trace: 'retain-on-failure',
    screenshot: 'off'
  },
  webServer: {
    command: `node serve.mjs ${PORT}`,
    url: `http://127.0.0.1:${PORT}/`,
    reuseExistingServer: true,
    timeout: 20_000,
    stdout: 'pipe',
    stderr: 'pipe'
  }
});
