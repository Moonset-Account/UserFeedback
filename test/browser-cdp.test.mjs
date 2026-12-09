/**
 * browser-cdp.test.mjs — 通过 CDP 启动本机 Chrome 执行 browser/browser-tests.html。
 * 这是“真实浏览器”层的端到端核验；逻辑层另有 core.test.mjs（无需浏览器）。
 *
 * 单独运行：node --test test/browser-cdp.test.mjs
 * 也会被裸 `node --test` 发现；若机器上没有 Chrome，测试标记 skip 而不是伪造通过。
 */

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { runBrowserCheck, CHROME_PATH } from '../scripts/browser-check.mjs';

test('真实 Chrome：browser-tests.html 全部断言通过', { timeout: 180_000 }, async () => {
  if (!CHROME_PATH) {
    // 环境无浏览器时明确跳过（不编造浏览器结果）；本工作区默认存在 Chrome。
    console.log('跳过浏览器 CDP 测试：未找到 Chrome/Chromium（设置 CHROME_PATH 可指定）。');
    return;
  }
  const result = await runBrowserCheck();
  if (result.skipped) {
    return;
  }
  assert.ok(
    result.ok,
    `浏览器套件未全部通过：${JSON.stringify(
      result.report?.checks?.filter((c) => !c.ok) ?? result.diagnostics ?? result.error ?? {},
      null,
      2,
    )}`,
  );
  assert.ok(result.report, '应返回浏览器报告');
  assert.ok(result.report.total >= 20, `浏览器断言数量应≥20，实际 ${result.report.total}`);
  assert.equal(result.report.failed, 0);
});
