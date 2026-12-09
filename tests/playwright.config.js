/* Playwright 配置（可选测试通道）。
 * 主核验通道是 `node tests/browser-check.mjs`，零依赖、直接驱动系统 Chrome。
 * 仅当环境中已安装 @playwright/test 时使用：npm run test:pw
 * 不联网安装任何东西；webServer 用本机 python3 静态服务 web/。
 */
const path = require('node:path');

module.exports = {
  testDir: __dirname,
  testMatch: /playwright\.spec\.js$/,
  timeout: 45000,
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: process.env.PROOF_BASE_URL || 'http://127.0.0.1:8123',
    headless: true,
    channel: process.env.PW_CHANNEL || 'chrome', // 优先用系统 Google Chrome，免下载浏览器
    trace: 'off',
  },
  webServer: process.env.PROOF_BASE_URL
    ? undefined
    : {
        command: 'python3 -m http.server 8123 --bind 127.0.0.1 --directory web',
        cwd: path.resolve(__dirname, '..'),
        url: 'http://127.0.0.1:8123/index.html',
        reuseExistingServer: true,
        timeout: 15000,
      },
};
