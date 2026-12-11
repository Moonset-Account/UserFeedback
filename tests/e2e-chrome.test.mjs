/**
 * e2e-chrome.test.mjs —— 以 node:test 包装真实 Chrome E2E，
 * 便于通过 `node --test tests/e2e-chrome.test.mjs` 执行与纳入测试报告。
 * （直接运行 tests/e2e-chrome.mjs 等价，输出更详细的逐项 ok/not ok。）
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { runE2E } from './e2e-chrome.mjs';

test('真实 Chrome：历史退回分享 + 同源两跳 + 片段保留 + 隐私零命中', { timeout: 240000 }, async (t) => {
  const result = await runE2E();
  if (result.skipped) {
    t.skip('未找到本机 Chrome/Chromium，跳过浏览器 E2E（HTTP 集成测试已覆盖链路）');
    return;
  }
  assert.equal(result.failures.length, 0,
    'E2E 失败项：\n' + result.failures.map((f) => ` - ${f.name} :: ${f.detail}`).join('\n'));
  assert.ok(result.passed >= 20, `E2E 断言数异常：${result.passed}/${result.total}`);
});
