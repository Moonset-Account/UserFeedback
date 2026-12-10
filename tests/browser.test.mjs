// 把可选的 Playwright 端到端核验纳入 node:test 运行器：
//   node --test tests/browser.test.mjs
// 本机缺少 Playwright/Chromium 时该测试记为 skip，而不是失败。
import test from 'node:test';
import assert from 'node:assert/strict';
import { runBrowserCheck } from './browser-check.mjs';

test('真实浏览器：样例像素、单次绘制预算、事件路径与 verify.html 套件', async (t) => {
  const result = await runBrowserCheck({ port: Number(process.env.BROWSER_PORT || 8141), verbose: true });
  if (result.status === 'skip') {
    t.skip(result.reason);
    return;
  }
  assert.equal(result.status, 'pass', '浏览器核验失败:\n- ' + result.failures.join('\n- '));
  assert.ok(result.report && result.report.verify);
  assert.equal(result.report.verify.failed, 0);
});
