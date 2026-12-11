// tests/browser-cdp.test.mjs
// 把 scripts/run-browser-check.mjs 的真实 Chrome CDP 核验包装成 node:test 用例，
// 这样在受限 shell 中也可用 `node --test tests/browser-cdp.test.mjs` 运行
// （与 `node scripts/run-browser-check.mjs` 等价；后者是给 npm/人工使用的入口）。
//
// 该用例会：启动本地静态服务 → 启动本机 Chrome headless →
// 运行 tests/browser-tests.html 的全部真实 Cache API 断言 →
// 驱动 index.html 完成一次真实退场并核验 DOM/缓存/审计。
// 无浏览器时运行器返回 skipped（exitCode=0），可在无图形环境的 CI 中跳过。

import test from 'node:test';
import assert from 'node:assert/strict';
import { runBrowserCheck } from '../scripts/run-browser-check.mjs';

test('真实 Chrome：浏览器断言页 + 主入口退场 UI 场景全部通过', { timeout: 240000 }, async () => {
  const result = await runBrowserCheck();
  if (result.skipped) {
    console.log('[browser-cdp] 本机未发现 Chrome/Chromium，跳过；请在有浏览器的环境运行 npm run test:browser。');
    return;
  }
  assert.equal(result.exitCode, 0, `浏览器核验失败：${(result.failures ?? []).join('\n\n')}`);
});
