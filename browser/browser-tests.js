/**
 * browser-tests.js — 在真实浏览器（Chrome，经 CDP 启动）中运行的断言套件。
 * 由 browser/browser-tests.html 以 ESM 加载；结果写入 window.__BROWSER_TEST_REPORT__
 * 与 #browser-report，scripts/browser-check.mjs 轮询该全局并据此退出。
 *
 * 所有输入均为合成数据；不访问网络（模块全部来自同源静态服务）。
 */

import {
  CoalescedDragTracker,
  ManualFrameClock,
  createTrackGeometry,
} from '../src/drag-core.js';
import { createStageView } from '../src/render.js';
import { createDragApp } from '../src/app.js';
import {
  buildCanonical96,
  buildGapLanding,
  buildJumpSweep,
} from '../src/scenarios.js';

const checks = [];

function check(name, condition, detail = '') {
  checks.push({ name, ok: Boolean(condition), detail: detail === '' ? '' : String(detail) });
}

function deepEqual(name, actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  check(name, a === e, `actual=${a} expected=${e}`);
}

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const waitFrames = (count = 2) =>
  new Promise((resolve) => {
    let remaining = count;
    const tick = () => {
      remaining -= 1;
      if (remaining <= 0) resolve();
      else requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  });

/** 从序列化后的 transform 中解析标记 y（浏览器会把 1920.00px 规范化为 1920px）。 */
function transformY(el) {
  const match = /translate3d\([^,]+,\s*(-?[\d.]+)/.exec(el.style.transform || '');
  return match ? Number(match[1]) : Number.NaN;
}

function runManualScenario(scenario, geometry, sink, handlers = {}) {
  const clock = new ManualFrameClock();
  const tracker = new CoalescedDragTracker({
    targets: geometry.targets,
    start: scenario.start,
    scheduleFrame: clock.scheduleFrame,
    writePosition: sink ?? (() => {}),
    onPass: handlers.onPass ?? null,
    onHitChange: handlers.onHitChange ?? null,
  });
  scenario.windows.forEach((records, w) => {
    for (const record of records) tracker.record(record, { window: w });
    clock.pump();
  });
  return { tracker, clock };
}

async function run() {
  const geometry = createTrackGeometry();
  const ids32 = geometry.targets.map((t) => t.id);

  // ---------- A. 浏览器引擎中的核心题面场景（手动帧时钟，确定性） ----------
  const canonical = buildCanonical96(geometry);
  const core = runManualScenario(canonical, geometry);
  deepEqual('A1  canonical 经过序列 T01..T32',
    core.tracker.crossings.map((p) => p.targetId), ids32);
  check('A2  canonical 记录数 96', core.tracker.recordsReceived === 96, core.tracker.recordsReceived);
  check('A3  canonical 合并写入 3 次（≤3 窗口）', core.tracker.writeCount === 3, core.tracker.writeCount);
  check('A4  canonical flush 帧数 3', core.tracker.frameCount === 3, core.tracker.frameCount);

  const gapLanding = buildGapLanding(geometry);
  const gapRun = runManualScenario(gapLanding, geometry);
  deepEqual('A5  末落点在缝隙：中途 T01/T02/T03 全保留',
    gapRun.tracker.crossings.map((p) => p.targetId), ['T01', 'T02', 'T03']);
  check('A6  末落点命中为 null（无命中）', gapRun.tracker.hitId === null, gapRun.tracker.hitId);
  check('A7  缝隙场景整窗只写 1 次', gapRun.tracker.writeCount === 1, gapRun.tracker.writeCount);

  const jump = buildJumpSweep(geometry);
  const jumpRun = runManualScenario(jump, geometry);
  deepEqual('A8  单段跨越 32 目标序列完整',
    jumpRun.tracker.crossings.map((p) => p.targetId), ids32);
  check('A9  单段跨越只写 1 次', jumpRun.tracker.writeCount === 1, jumpRun.tracker.writeCount);

  // ---------- B. 真实 DOM 呈现层与 style.transform 写入计数 ----------
  const domHost = document.getElementById('core-fixture');
  const view = createStageView(domHost, geometry);
  const domScenario = buildCanonical96(geometry);
  const domRun = runManualScenario(
    domScenario,
    geometry,
    (position, info) => {
      view.writeMarker(position);
      view.addLandingPin(position, `落点${info.frame}`);
    },
    { onPass: (pass) => view.markTargetPassed(pass.targetId, pass.seq) },
  );
  check('B1  渲染了 32 个目标 DOM', view.targetEls.size === 32, view.targetEls.size);
  check('B2  DOM 实际 transform 写入 = 3', view.domMainWrites === 3, view.domMainWrites);
  check('B3  tracker 写入计数与 DOM 写入计数一致',
    domRun.tracker.writeCount === view.domMainWrites);
  const finalY = domScenario.windows[2][31].y;
  check('B4  主标记 transform 停在第三窗口最后落点',
    Math.abs(transformY(view.marker) - finalY) < 1e-6,
    `transform=${view.marker.style.transform}, parsedY=${transformY(view.marker)}, expected=${finalY}`);
  check('B5  三个窗口落点图钉已渲染',
    view.pinsLayer.querySelectorAll('.landing-pin').length === 3,
    view.pinsLayer.querySelectorAll('.landing-pin').length);
  check('B6  32 个目标都带 is-passed 标记',
    domHost.querySelectorAll('.target.is-passed').length === 32,
    domHost.querySelectorAll('.target.is-passed').length);
  check('B7  终点为底部无命中区，无 active 目标',
    domHost.querySelectorAll('.target.is-active').length === 0);
  check('B8  目标高度标签两两不同且与几何一致', (() => {
    const labels = [...domHost.querySelectorAll('.target-height')].map((el) => el.textContent.trim());
    const expected = geometry.targets.map((t) => `高 ${t.h}px`);
    return JSON.stringify(labels) === JSON.stringify(expected);
  })());

  // ---------- C. 真实 requestAnimationFrame 合并 ----------
  const rafHost = document.createElement('div');
  document.body.appendChild(rafHost);
  const rafView = createStageView(rafHost, geometry);
  let rafSinkWrites = 0;
  const rafTracker = new CoalescedDragTracker({
    targets: geometry.targets,
    start: { x: geometry.width / 2, y: 0 },
    scheduleFrame: (cb) => requestAnimationFrame(cb),
    writePosition: (position) => {
      rafSinkWrites += 1;
      rafView.writeMarker(position);
    },
  });
  for (let i = 0; i < 40; i += 1) {
    rafTracker.record({ x: geometry.width / 2, y: 10 + i * 5 });
  }
  await waitFrames(2);
  check('C1  真实 rAF：同一帧 40 条记录合并为 1 次写入', rafSinkWrites === 1, rafSinkWrites);
  const firstLastY = 10 + 39 * 5;
  check('C2  真实 rAF：标记呈现本批最后落点',
    Math.abs(transformY(rafView.marker) - firstLastY) < 1e-6,
    `${rafView.marker.style.transform}, parsedY=${transformY(rafView.marker)}`);
  for (let i = 0; i < 10; i += 1) {
    rafTracker.record({ x: geometry.width / 2, y: 400 + i * 3 });
  }
  await waitFrames(2);
  check('C3  真实 rAF：第二帧批次后累计 2 次写入', rafSinkWrites === 2, rafSinkWrites);
  rafHost.remove();

  // ---------- D. createDragApp 端到端：点击等价的 runScenario + 真实 DOM 计数 ----------
  const appHost = document.getElementById('app-fixture-canonical');
  const app = createDragApp(appHost, { pacing: 0 });
  const appReport = await app.runScenario('canonical');
  check('D1  App canonical 报告 ok', appReport?.ok === true,
    appReport ? JSON.stringify(appReport.checks.filter((c) => !c.ok)) : 'no report');
  const q = (sel) => appHost.querySelector(sel);
  deepEqual('D2  面板记录数 = 96', q('[data-testid="stat-records"]').textContent, '96');
  deepEqual('D3  面板合并写入 = 3', q('[data-testid="stat-writes"]').textContent, '3');
  deepEqual('D4  面板旧实现直写 = 96', q('[data-testid="stat-naive"]').textContent, '96');
  deepEqual('D5  面板 flush 窗口 = 3', q('[data-testid="stat-frames"]').textContent, '3');
  deepEqual('D6  面板保留经过 = 32', q('[data-testid="stat-passes"]').textContent, '32');
  const chips = [...appHost.querySelectorAll('.seq-chip')];
  check('D7  序列芯片 32 个且首尾 T01/T32',
    chips.length === 32 && chips[0].textContent === 'T01' && chips[31].textContent === 'T32',
    `${chips.length} chips, first=${chips[0]?.textContent}, last=${chips[31]?.textContent}`);
  check('D8  verdict 显示通过', q('[data-testid="verdict"]').textContent.includes('✓ 通过'),
    q('[data-testid="verdict"]').textContent);
  check('D9  App 主标记真实 DOM 写入 3 次', app.view.domMainWrites === 3, app.view.domMainWrites);
  check('D10 App 幽灵标记真实 DOM 写入 96 次', app.view.domGhostWrites === 96, app.view.domGhostWrites);
  check('D11 window.__DRAG_LAB__ 已暴露供控制台核验', window.__DRAG_LAB__ === app);
  app.destroy();

  // ---------- E. 真实合成 PointerEvent 拖动（经真实监听器与坐标换算） ----------
  const pointerHost = document.getElementById('app-fixture-pointer');
  const pointerApp = createDragApp(pointerHost, { pacing: 0 });
  await wait(60); // 让布局/样式完成（getBoundingClientRect 本身也会强制布局）
  const viewport = pointerApp.view.viewport;
  const targetEl = (id) => pointerHost.querySelector(`[data-testid="target-${id}"]`);
  const clientYOf = (id) => {
    const rect = targetEl(id).getBoundingClientRect();
    return rect.top + rect.height / 2;
  };
  const clientX = targetEl('T02').getBoundingClientRect().left + 30;
  const dispatchPointer = (type, y, pointerId = 7) => {
    const event = new PointerEvent(type, {
      bubbles: true,
      cancelable: true,
      composed: true,
      pointerId,
      pointerType: 'mouse',
      button: 0,
      buttons: type === 'pointerup' ? 0 : 1,
      isPrimary: true,
      clientX,
      clientY: y,
    });
    viewport.dispatchEvent(event);
  };
  dispatchPointer('pointerdown', clientYOf('T01'));
  dispatchPointer('pointermove', clientYOf('T02'));
  dispatchPointer('pointermove', clientYOf('T03'));
  dispatchPointer('pointermove', clientYOf('T04'));
  dispatchPointer('pointerup', clientYOf('T04'));
  await waitFrames(3);

  const state = pointerApp.state;
  deepEqual('E1  Pointer 拖动按序经过 T01..T04', state.passes.slice(0, 4), ['T01', 'T02', 'T03', 'T04']);
  check('E2  同一突发内多条 pointermove 合并为 1 次写入', state.fixedWrites === 1, state.fixedWrites);
  deepEqual('E3  面板写入计数同步为 1',
    pointerHost.querySelector('[data-testid="stat-writes"]').textContent, '1');
  check('E4  最后命中 T04', state.hitId === 'T04', state.hitId);
  check('E5  轨道中 T04 为 active 高亮',
    targetEl('T04').classList.contains('is-active'));
  pointerApp.destroy();

  // ---------- 汇总 ----------
  const passed = checks.filter((c) => c.ok).length;
  const report = {
    ok: passed === checks.length,
    passed,
    failed: checks.length - passed,
    total: checks.length,
    checks,
    userAgent: navigator.userAgent,
    href: location.href,
    finishedAt: new Date().toISOString(),
  };
  window.__BROWSER_TEST_REPORT__ = report;
  const lines = [
    `浏览器断言：${passed}/${checks.length} 通过`,
    ...checks.map((c, i) => `${c.ok ? 'PASS' : 'FAIL'} ${String(i + 1).padStart(2, '0')}  ${c.name}${c.ok ? '' : `\n      └─ ${c.detail}`}`),
    report.ok ? '\nALL BROWSER CHECKS PASSED' : '\nBROWSER CHECKS FAILED',
  ];
  const reportEl = document.getElementById('browser-report');
  reportEl.textContent = lines.join('\n');
  reportEl.className = report.ok ? 'summary-ok' : 'summary-bad';
  console.log('[browser-tests]', report.ok ? 'ALL PASSED' : 'FAILED', `${passed}/${checks.length}`);
}

run().catch((error) => {
  const report = {
    ok: false,
    passed: checks.filter((c) => c.ok).length,
    failed: checks.filter((c) => !c.ok).length + 1,
    total: checks.length + 1,
    checks: [
      ...checks,
      { name: '套件顶层异常', ok: false, detail: error?.stack || String(error) },
    ],
    fatal: String(error),
    finishedAt: new Date().toISOString(),
  };
  window.__BROWSER_TEST_REPORT__ = report;
  const el = document.getElementById('browser-report');
  if (el) el.textContent = `FATAL: ${error?.stack || error}\n\n${JSON.stringify(report, null, 2)}`;
  console.error('[browser-tests] fatal', error);
});
