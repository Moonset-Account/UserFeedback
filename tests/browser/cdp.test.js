/**
 * tests/browser/cdp.test.js
 * 以 node:test 包装的真实 Chrome CDP 集成测试：
 * 在进程内启动零依赖静态服务，然后调用 run-browser-tests.mjs 的完整流程
 * （打开 tests/browser/run.html 执行浏览器套件，并冒烟 index/buggy 入口）。
 *
 * 运行：node --test tests/browser/cdp.test.js
 * （规范的一键入口仍是 bash scripts/run-tests.sh 或 node scripts/verify-all.mjs）
 *
 * 若环境中没有 Chrome/Chromium，本测试标记 skip（同一套浏览器断言仍可人工
 * 用任意桌面浏览器打开 /tests/browser/run.html 执行）。
 */

import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';

import { createStaticServer } from '../../scripts/verify-all.mjs';
import { runBrowserTests } from './run-browser-tests.mjs';

function findChrome() {
  if (process.env.CHROME_BIN && fs.existsSync(process.env.CHROME_BIN)) {
    return process.env.CHROME_BIN;
  }
  const candidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/opt/google/chrome/chrome',
  ];
  return candidates.find((candidate) => fs.existsSync(candidate)) || null;
}

test('真实 Chrome：浏览器套件 9 项 + index/buggy 入口 32 轮核验全部通过', { timeout: 240000 }, async (t) => {
  const chromeBin = findChrome();
  if (!chromeBin) {
    t.skip('未找到 Chrome/Chromium；请安装后重试，或用浏览器打开 tests/browser/run.html');
    return;
  }

  const server = createStaticServer();
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  const address = server.address();
  const baseUrl = `http://127.0.0.1:${address.port}`;
  console.log(`[cdp.test] 内嵌静态服务: ${baseUrl}；浏览器: ${chromeBin}`);

  try {
    const exitCode = await runBrowserTests({
      baseUrl,
      chromeBin,
      help: false,
    });
    assert.equal(exitCode, 0, `CDP 浏览器测试返回退出码 ${exitCode}，请查看上方浏览器测试输出`);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
});
