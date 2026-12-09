/**
 * browser-e2e.test.js — 真实浏览器端到端测试（node:test 驱动本机 Chrome/Chromium）。
 *
 * 通过 scripts/browser-verify.mjs 的 CDP 运行器：
 *  1. 在 127.0.0.1 随机端口启动 python 静态服务；
 *  2. 启动本机 Chrome headless 打开 verify.html（其内部用同源 iframe 驱动真实 index.html）；
 *  3. 经 CDP 等待 window.__VERIFY_RESULT__，断言题面全部硬性指标。
 *
 * 找不到 Chromium 系浏览器时显式 skip（不伪造通过）；浏览器存在但场景失败则 FAIL。
 */

import test from 'node:test';
import assert from 'node:assert/strict';
import { runBrowserVerification, findChrome } from '../scripts/browser-verify.mjs';

test('真实浏览器：verify.html 完成 32 次 + 45 组件换序 32 次，全部硬性指标通过', { timeout: 180000 }, async (t) => {
  if (!findChrome()) {
    t.skip('本机未找到 Chrome/Chromium/Edge；可运行 bash scripts/run-browser-verify.sh 或手动打开 verify.html');
    return;
  }

  const { result, pageErrors, consoleMessages } = await runBrowserVerification({
    resultTimeoutMs: 90000,
  });

  if (pageErrors.length) {
    console.log('页面异常：\n' + pageErrors.join('\n'));
  }
  if (consoleMessages.length) {
    console.log('控制台（尾部）：\n' + consoleMessages.slice(-20).join('\n'));
  }

  assert.equal(result.overallPass, true, `浏览器核验未通过：${JSON.stringify(result.summary ?? result, null, 2)}`);

  const A = result.phases?.A;
  const B = result.phases?.B;
  assert.ok(A && B, '报告缺少阶段 A/B 数据');

  // 阶段 A：32 卡、32 步全部即时正确、其余 31 张零扰动、零泄漏。
  assert.equal(A.count, 32);
  assert.equal(A.toggles, 32);
  assert.equal(A.exportMismatches, 0);
  assert.equal(A.otherCardCount, 31);
  assert.equal(A.totalOtherCardDisturbances, 0);
  assert.equal(A.leakHits + A.bodyLeakHits, 0);
  assert.equal(A.domOrderMismatches, 0);
  assert.equal(A.visualOrderMismatches, 0);
  assert.equal(A.formatChecks, 3);
  assert.equal(A.steps.length, 32);
  for (const step of A.steps) {
    assert.equal(step.pass, true, `阶段A 步骤 ${step.step} 失败：${step.problems.join('；')}`);
  }

  // 阶段 B：45 卡、顺序交换为 default+named、32 步全对、其余 44 张零扰动。
  assert.equal(B.count, 45);
  assert.deepEqual(B.slotOrder, ['default', 'named']);
  assert.equal(B.toggles, 32);
  assert.equal(B.exportMismatches, 0);
  assert.equal(B.otherCardCount, 44);
  assert.equal(B.totalOtherCardDisturbances, 0);
  assert.equal(B.leakHits + B.bodyLeakHits, 0);
  assert.equal(B.domOrderMismatches, 0);
  assert.equal(B.visualOrderMismatches, 0);
  assert.equal(B.formatChecks, 3);
  for (const step of B.steps) {
    assert.equal(step.pass, true, `阶段B 步骤 ${step.step} 失败：${step.problems.join('；')}`);
  }

  assert.equal(result.summary.checksPassed, result.summary.checksTotal);
});
