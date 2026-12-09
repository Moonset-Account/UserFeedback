// 浏览器端到端核验（node:test 包装 scripts/verify.mjs 的 CDP 套件）。
// 运行：node --test tests/browser.test.mjs
// 或随 npm test 一起执行（需要本机有 Chrome/Chromium；仅访问 127.0.0.1）。
import test from 'node:test';
import assert from 'node:assert/strict';
import { runVerification } from '../scripts/verify.mjs';

test('五个浏览器场景全部满足题面验收（默认/反向/仅乙/启用丙/缺陷对照）', { timeout: 240000 }, async () => {
  const report = await runVerification();
  const failures = report.checks.filter((c) => !c.ok);
  assert.equal(
    report.failed,
    0,
    '浏览器核验存在失败项：\n' + failures.map((c) => `  [${c.scenario}] ${c.name} :: ${c.detail || ''}`).join('\n'),
  );
  assert.ok(report.passed >= 30, `期望至少 30 项断言，实际 ${report.passed}`);
  assert.equal(report.unitsBytes <= report.budgetBytes, true);
});
