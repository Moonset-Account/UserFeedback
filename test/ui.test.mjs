import test from 'node:test';
import assert from 'node:assert/strict';
import { runBrowserE2E } from './ui.e2e.mjs';

test('真实浏览器端到端：加载、节选、遮蔽、交付、错误与性能', { timeout: 180_000 }, async (t) => {
  const result = await runBrowserE2E();
  if (result.status === 'skipped') {
    t.skip(result.message);
    return;
  }
  assert.equal(result.status, 'passed', `E2E 状态：${result.status} ${result.message ?? ''}`);
});
