import { test } from 'node:test';
import assert from 'node:assert/strict';
import { runBrowserSmoke } from '../scripts/browser-smoke.mjs';

// 真实浏览器端到端核验：headless Chrome 打开静态入口，
// 页面内模块自检（含 Web Worker 真实堆栈）必须全部通过。
// 本机没有浏览器时返回 skip，不算失败（Node 核心套件已覆盖全部逻辑）。
test('浏览器冒烟：headless Chrome 打开入口并写出 SELFTEST_ALL_PASS', { timeout: 120000 }, async () => {
  const result = await runBrowserSmoke({ log: () => {} });
  if (result.status === 'skip') {
    console.log('[browser-smoke] SKIP:', result.message);
    return;
  }
  assert.equal(result.status, 'pass',
    `浏览器冒烟失败：${result.message}\n${(result.details ?? []).join('\n')}`);
});
