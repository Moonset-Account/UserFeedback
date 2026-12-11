// 浏览器 E2E 的 node:test 入口，便于 `node --test test/` 统一执行。
// 实际 CDP 驱动逻辑在 ./browser-cdp.mjs，也可直接 `node test/browser-cdp.mjs`。

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { runBrowserSuite } from './browser-cdp.mjs';

test('真实 Chrome 浏览器：样例入口的两类 Referer 契约、单次请求与交错回执', async () => {
  const result = await runBrowserSuite();
  if (result.skipped) {
    console.log('  [skip] 本机未找到 Chrome/Chromium，浏览器核验跳过。');
    return;
  }
  assert.equal(
    result.failures.length,
    0,
    result.failures.map((f) => `\n  - ${f.name}\n    ${f.detail}`).join('')
  );
});
