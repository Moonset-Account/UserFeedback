/**
 * cdp-layout-audit.mjs —— 用真实本机 Chrome（Headless + CDP）核验题面性能条款：
 *
 *   1) 37 行样本一次切换宽度：CDP Performance.getMetrics().LayoutCount 增量 ≤ 5；
 *      页面内批次布局读取计数 = 0；切换后真实 DOM 几何核验全部通过；
 *   2) 再切回标准宽度，连续第二批同样 ≤ 5；
 *   3) 朴素逐行反例：页面仪表精确计数 38 次布局强制读取，
 *      并读取 CDP 原生 LayoutCount 增量作为“38 次浏览器布局”的真实旁证（应 ≥ 37）。
 *
 * 同时保存截图与 JSON 报告到 test-results/。
 * 用法：node test/cdp-layout-audit.mjs
 */

import { writeFileSync, mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import {
  WORKSPACE_ROOT,
  startStaticServer,
  launchChrome,
  waitForPageExpression,
} from './cdp-utils.mjs';

const PORT = Number(process.env.PORT ?? 8123);
const LAYOUT_BUDGET = 5;

function assert(condition, message, failures) {
  if (!condition) failures.push(message);
  console.log(`${condition ? 'PASS' : 'FAIL'}  ${message}`);
}

async function screenshot(client, file) {
  const shot = await client.send('Page.captureScreenshot', { format: 'png' });
  const dir = join(WORKSPACE_ROOT, 'test-results');
  mkdirSync(dir, { recursive: true });
  writeFileSync(join(dir, file), Buffer.from(shot.data, 'base64'));
  console.log(`       截图已保存 test-results/${file}`);
}

async function layoutDelta(client, action) {
  const before = await client.getMetrics();
  const actionResult = await action();
  await sleep(450); // 等待帧末布局/绘制与计数器稳定
  const after = await client.getMetrics();
  return {
    actionResult,
    layoutDelta: after.LayoutCount - before.LayoutCount,
    recalcStyleDelta: after.RecalcStyleCount - before.RecalcStyleCount,
    layoutDurationDelta: (after.LayoutDuration ?? 0) - (before.LayoutDuration ?? 0),
  };
}

async function main() {
  const failures = [];
  const server = await startStaticServer(PORT);
  const chrome = await launchChrome(`http://127.0.0.1:${PORT}/index.html?audit=1`, {
    width: 1440,
    height: 1000,
  });

  const report = { generatedAt: new Date().toISOString(), budget: LAYOUT_BUDGET, stages: {} };

  try {
    await waitForPageExpression(chrome.client, 'window.__AUDIT__ && window.__AUDIT__.ready === true', {
      timeout: 30_000,
    });
    await sleep(900); // 让首屏校准区与 37 行初次渲染完全稳定

    console.log('\n========== 审计 1：37 行一次切换 960 → 1180（优化批处理） ==========');
    const stage1 = await layoutDelta(chrome.client, () =>
      chrome.client.evaluate('window.__AUDIT__.runBatchedSwitch(1180)'),
    );
    report.stages.batchedWide = stage1;
    console.log(`       页面批次布局读取 meterTotal = ${stage1.actionResult.meterTotal} ${JSON.stringify(stage1.actionResult.meterCounts)}`);
    console.log(`       几何核验：${stage1.actionResult.passedRows}/${stage1.actionResult.rowCount} ok=${stage1.actionResult.geometryOk}`);
    console.log(`       CDP 原生 LayoutCount 增量 = ${stage1.layoutDelta}；RecalcStyle 增量 = ${stage1.recalcStyleDelta}`);
    assert(stage1.layoutDelta <= LAYOUT_BUDGET,
      `优化批处理原生布局 ${stage1.layoutDelta} 次 ≤ 预算 ${LAYOUT_BUDGET}`, failures);
    assert(stage1.actionResult.meterTotal === 0, '优化批处理写阶段布局读取为 0', failures);
    assert(stage1.actionResult.geometryOk === true,
      `切换后 37 行几何全部铺满且边线方向正确${stage1.actionResult.failures?.length ? `：${stage1.actionResult.failures[0]}` : ''}`,
      failures);

    await screenshot(chrome.client, 'index-wide-top.png');
    await chrome.client.evaluate("document.querySelector('#samples-heading').scrollIntoView({block:'start'})", { awaitPromise: false });
    await sleep(400);
    await screenshot(chrome.client, 'index-wide-rows.png');
    await chrome.client.evaluate('window.scrollTo(0, 0)', { awaitPromise: false });
    await sleep(300);

    console.log('\n========== 审计 2：同批切回 1180 → 960（连续第二批） ==========');
    const stage2 = await layoutDelta(chrome.client, () =>
      chrome.client.evaluate('window.__AUDIT__.runSwitchBack(960)'),
    );
    report.stages.batchedBack = stage2;
    console.log(`       页面批次布局读取 meterTotal = ${stage2.actionResult.meterTotal}`);
    console.log(`       几何核验 ok=${stage2.actionResult.geometryOk}`);
    console.log(`       CDP 原生 LayoutCount 增量 = ${stage2.layoutDelta}`);
    assert(stage2.layoutDelta <= LAYOUT_BUDGET,
      `回切批次原生布局 ${stage2.layoutDelta} 次 ≤ ${LAYOUT_BUDGET}`, failures);
    assert(stage2.actionResult.geometryOk === true, '回切后几何核验仍全部通过', failures);

    console.log('\n========== 审计 3：朴素逐行反例（独立 37 行夹具，复现 38 次） ==========');
    const stage3 = await layoutDelta(chrome.client, () =>
      chrome.client.evaluate('window.__AUDIT__.runNaiveBenchmark()'),
    );
    report.stages.naiveBaseline = stage3;
    console.log(`       页面仪表计数 = ${stage3.actionResult.meterTotal} ${JSON.stringify(stage3.actionResult.counts)}`);
    console.log(`       CDP 原生 LayoutCount 增量 = ${stage3.layoutDelta}`);
    assert(stage3.actionResult.meterTotal === 38,
      `朴素反例布局强制读取恰好 38（实际 ${stage3.actionResult.meterTotal}）`, failures);
    assert(
      (stage3.actionResult.counts.offsetWidth ?? 0) === 37 &&
      (stage3.actionResult.counts.offsetHeight ?? 0) === 1,
      '计数构成 = 37 × offsetWidth + 1 × offsetHeight', failures,
    );
    assert(stage3.layoutDelta >= 37,
      `朴素反例真实原生布局 ${stage3.layoutDelta} 次 ≥ 37，佐证题面 38 次布局`, failures);

    console.log('\n========== 审计 4：同一基准夹具上的优化批处理 ==========');
    const stage4 = await layoutDelta(chrome.client, () =>
      chrome.client.evaluate('window.__AUDIT__.runBatchedOnBenchmark()'),
    );
    report.stages.batchedBench = stage4;
    console.log(`       页面批次布局读取 meterTotal = ${stage4.actionResult.meterTotal}`);
    console.log(`       CDP 原生 LayoutCount 增量 = ${stage4.layoutDelta}`);
    assert(stage4.actionResult.meterTotal === 0, '基准夹具优化批处理布局读取为 0', failures);
    assert(stage4.layoutDelta <= LAYOUT_BUDGET,
      `基准夹具优化批处理原生布局 ${stage4.layoutDelta} 次 ≤ ${LAYOUT_BUDGET}`, failures);

    if (chrome.pageErrors.length > 0) {
      failures.push(`页面未捕获异常：${chrome.pageErrors.slice(0, 5).join(' | ')}`);
      console.log('\n页面异常：');
      chrome.pageErrors.slice(0, 10).forEach((e) => console.log(`  - ${e}`));
    }
    report.pageErrors = chrome.pageErrors;
    report.passed = failures.length === 0;

    const artifactDir = join(WORKSPACE_ROOT, 'test-results');
    mkdirSync(artifactDir, { recursive: true });
    writeFileSync(join(artifactDir, 'layout-audit.json'), JSON.stringify(report, null, 2), 'utf8');
    console.log(`\n报告已写入 test-results/layout-audit.json`);

    console.log('\n================ 审计结论 ================');
    if (failures.length === 0) {
      console.log(`全部核验通过：优化换宽原生布局 ${stage1.layoutDelta}/${LAYOUT_BUDGET}（去程）、${stage2.layoutDelta}/${LAYOUT_BUDGET}（回程）；朴素反例 ${stage3.actionResult.meterTotal} 次读取 / 原生 ${stage3.layoutDelta} 次布局。`);
    } else {
      console.log(`存在 ${failures.length} 项未通过：`);
      failures.forEach((f) => console.log(`  ✗ ${f}`));
      process.exitCode = 1;
    }
  } finally {
    chrome.stop();
    server.stop();
  }
}

main().catch((error) => {
  console.error('布局审计运行失败：', error);
  process.exit(1);
});
