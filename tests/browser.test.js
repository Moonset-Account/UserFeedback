// tests/browser.test.js
// 浏览器测试页 tests/browser.test.html 的执行脚本。
// 与 index.html 共用 js/app.js（同一个 mountGaugeApp），在真实浏览器中验证：
//   1. 几何与独立参考实现一致（正常 + 边界工况）
//   2. 核心验收（最先执行的重场景）：首次 打开24 → 展开37 全过程中，
//      PerformanceObserver 记录的 >=50ms 长任务为 0；同时实测 24/37 个
//      渲染圆点中心相对 SVG 的位置误差 <= 0.1 CSS px
//   3. 浏览器内采样成本标定（约 4ms/标记 的成本模型核验，仅记录不断言机器相关值）
//   4. 阳性对照：旧版同步绘制确实产生 >=50ms 长任务（证明观测有效、故障真实）
//   5. 独立倍率边界（sx=10/sy=2，标记恰好落拐角）DOM 精度
//   6. 页面验收场景 API（与按钮同一逻辑）与 N=2/N=64 数量边界
// 结果写入 window.__BROWSER_TEST_RESULT__，由 scripts/browser-runner.mjs 经 CDP 读取。

import { mountGaugeApp } from '../js/app.js';
import { LongTaskMonitor } from '../js/longtask-monitor.js';
import {
  planMarks,
  referenceMarkPositions,
  sampleMarkGeometry,
  SAMPLE_ITERATIONS,
  DEFAULT_VIEW,
} from '../js/geometry.js';

const TOL_PX = 0.1;
const result = {
  done: false,
  ok: false,
  startedAt: new Date().toISOString(),
  userAgent: navigator.userAgent,
  longtaskSupported: typeof PerformanceObserver !== 'undefined' &&
    PerformanceObserver.supportedEntryTypes?.includes('longtask') === true,
  cases: [],
  perf: {},
};
window.__BROWSER_TEST_RESULT__ = result;

const summaryEl = document.getElementById('test-summary');
const casesEl = document.getElementById('test-cases');
const perfEl = document.getElementById('test-perf');

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}

function renderCase(c) {
  const li = document.createElement('li');
  li.className = `test-case ${c.ok ? 'pass' : 'fail'}`;
  const detail = c.detail ? `<div class="test-case-detail">${escapeHtml(c.detail)}</div>` : '';
  li.innerHTML = `<div class="test-case-name">${c.ok ? '✔' : '✘'} ${escapeHtml(c.name)}</div>${detail}`;
  casesEl.appendChild(li);
}

function addCase(name, fn) {
  try {
    const detail = fn() ?? '';
    result.cases.push({ name, ok: true, detail: String(detail) });
    renderCase({ name, ok: true, detail });
  } catch (err) {
    result.cases.push({ name, ok: false, error: String(err && err.stack ? err.stack : err) });
    renderCase({ name, ok: false, detail: String(err && err.message ? err.message : err) });
  }
}

async function addCaseAsync(name, fn) {
  try {
    const detail = await fn() ?? '';
    result.cases.push({ name, ok: true, detail: String(detail) });
    renderCase({ name, ok: true, detail });
  } catch (err) {
    result.cases.push({ name, ok: false, error: String(err && err.stack ? err.stack : err) });
    renderCase({ name, ok: false, detail: String(err && err.message ? err.message : err) });
  }
}

function assert(cond, message) {
  if (!cond) throw new Error(message);
}

function assertThrows(fn, matcher, message) {
  try {
    fn();
  } catch (err) {
    const msg = String(err && err.message ? err.message : err);
    if (matcher && !matcher.test(msg)) {
      throw new Error(`${message || 'assertThrows'}：错误信息 "${msg}" 不匹配 ${matcher}`);
    }
    return;
  }
  throw new Error(message || '期望函数抛错，但未抛出');
}

/** 测量当前 DOM 中标记圆点中心相对 SVG 坐标系的误差（CSS px）。 */
function measureDomErrors(app, expectedPlans) {
  const dots = app.getDotElements();
  const svgRect = app.svg.getBoundingClientRect();
  const rows = [];
  let maxErr = 0;
  assert(dots.length === expectedPlans.length,
    `DOM 标记数 ${dots.length} != 计划数 ${expectedPlans.length}`);
  dots.forEach((dot, i) => {
    const r = dot.getBoundingClientRect();
    const cx = r.left + r.width / 2;
    const cy = r.top + r.height / 2;
    const ex = svgRect.left + expectedPlans[i].x;
    const ey = svgRect.top + expectedPlans[i].y;
    const err = Math.hypot(cx - ex, cy - ey);
    maxErr = Math.max(maxErr, err);
    if (i < 3 || i === expectedPlans.length - 1 || expectedPlans[i].atCorner) {
      rows.push(`#${i} plan=(${expectedPlans[i].x.toFixed(2)},${expectedPlans[i].y.toFixed(2)}) measured=(${ (cx - svgRect.left).toFixed(2)},${(cy - svgRect.top).toFixed(2)}) err=${err.toFixed(4)}px`);
    }
  });
  return { maxErr, rows };
}

async function main() {
  summaryEl.textContent = '测试运行中：正在挂载真实应用…';

  // 挂载与 index.html 完全相同的应用；不自动打开，由本测试驱动验收序列。
  const app = mountGaugeApp(document.getElementById('app'), { autoOpen: false });
  window.__GaugeApp = app;

  // ---------- 1. 纯几何（浏览器内同一模块，全部轻量同步） ----------
  addCase('几何：默认视图两段屏幕长度 = 32×6=192、32×5=160，总长 352', () => {
    const { path } = planMarks(24, DEFAULT_VIEW);
    assert(Math.abs(path.horizontalLength - 192) < 1e-9, `水平段 ${path.horizontalLength}`);
    assert(Math.abs(path.verticalLength - 160) < 1e-9, `竖直段 ${path.verticalLength}`);
    assert(Math.abs(path.totalLength - 352) < 1e-9, `总长 ${path.totalLength}`);
    return `Lh=${path.horizontalLength} Lv=${path.verticalLength} L=${path.totalLength}`;
  });

  addCase('几何：24/37 标记含精确两端且相邻弧距相等', () => {
    const out = [];
    for (const n of [24, 37]) {
      const { marks, step } = planMarks(n, DEFAULT_VIEW);
      assert(marks[0].atStart && marks[0].x === 110 && marks[0].y === 96, '起点未精确锚定');
      assert(marks[n - 1].atEnd && Math.abs(marks[n - 1].x - 302) < 1e-9 && Math.abs(marks[n - 1].y - 256) < 1e-9, '终点未精确锚定');
      for (let i = 1; i < n; i += 1) {
        assert(Math.abs((marks[i].arc - marks[i - 1].arc) - step) < 1e-8 * step, `N=${n} i=${i} 弧距不等`);
      }
      out.push(`N=${n} step=${step.toFixed(4)}`);
    }
    return out.join('；');
  });

  addCase('几何：与独立参考实现一致（10 组正常/边界倍率与数量）', () => {
    const matrix = [
      [2, DEFAULT_VIEW], [3, DEFAULT_VIEW], [7, { originX: 110, originY: 96, scaleX: 10, scaleY: 2 }],
      [12, DEFAULT_VIEW], [24, DEFAULT_VIEW], [37, DEFAULT_VIEW],
      [37, { originX: 120, originY: 80, scaleX: 0.5, scaleY: 0.25 }],
      [37, { originX: 0, originY: 0, scaleX: 0.001, scaleY: 0.001 }],
      [64, { originX: 700, originY: 520, scaleX: 12, scaleY: 2 }],
      [5, { originX: 100, originY: 100, scaleX: 1, scaleY: 1 }],
    ];
    let maxErr = 0;
    for (const [n, view] of matrix) {
      const { marks } = planMarks(n, view);
      const ref = referenceMarkPositions(n, view);
      for (let i = 0; i < n; i += 1) {
        maxErr = Math.max(maxErr, Math.hypot(marks[i].x - ref[i].x, marks[i].y - ref[i].y));
      }
    }
    assert(maxErr < 1e-9, `参考实现偏差 ${maxErr}`);
    return `maxDiff=${maxErr.toExponential(2)}px`;
  });

  addCase('几何：拐角两侧按放大后距离计算（sx=10/sy=2,N=7 时 #5 恰在拐角）', () => {
    const view = { originX: 110, originY: 96, scaleX: 10, scaleY: 2 };
    const marks = planMarks(7, view).marks;
    assert(marks[5].atCorner, '第 5 个标记应在拐角');
    assert(Math.abs(marks[5].x - 430) < 1e-9 && Math.abs(marks[5].y - 96) < 1e-9, '拐角坐标错误');
    assert(marks[4].segment === 'horizontal' && Math.abs(marks[4].x - 366) < 1e-9, '拐角前一侧应按 sx 计');
    assert(marks[6].atEnd && Math.abs(marks[6].y - 160) < 1e-9, '拐角后一侧应按 sy 计');
    return '#4=(366,96) 水平侧；#5=(430,96) 拐角；#6=(430,160) 竖直侧';
  });

  addCase('几何：非法数量与非正倍率抛错', () => {
    assertThrows(() => planMarks(1), /不小于 2/);
    assertThrows(() => planMarks(3.5), /整数/);
    assertThrows(() => planMarks(2, { ...DEFAULT_VIEW, scaleX: 0 }), /scaleX/);
    assertThrows(() => planMarks(2, { ...DEFAULT_VIEW, scaleY: -1 }), /scaleY/);
    return '4 个非法输入均被拒绝';
  });

  // ---------- 2. 核心验收（最先执行的重场景）：24 → 37 零长任务 + DOM 精度 ----------
  await addCaseAsync('核心验收：打开24→展开37 全过程 ≥50ms 长任务=0，且 24/37 点 DOM 误差 ≤0.1px', async () => {
    const monitor = new LongTaskMonitor(window);
    assert(monitor.supported, '当前浏览器不支持 PerformanceObserver longtask');
    monitor.start();
    // 静置一个周期并清空基线：排除页面启动/挂载所在任务的条目，
    // 使计数窗口严格覆盖本次“打开 24 → 展开 37”序列。
    await new Promise((resolve) => setTimeout(resolve, 300));
    monitor.clear();

    const r24 = await app.openLayer(24); // 首次打开标距层（24）
    assert(r24 && r24.cancelled !== true, 'openLayer(24) 未完成');
    const dom24 = measureDomErrors(app, app.getPlans());
    result.perf.dom24 = { maxErrorPx: Number(dom24.maxErr.toFixed(5)) };
    assert(dom24.maxErr <= TOL_PX, `24 点 DOM 最大误差 ${dom24.maxErr.toFixed(4)}px 超过 ${TOL_PX}px`);

    await new Promise((resolve) => setTimeout(resolve, 60)); // 宏任务边界 + 观察器送达
    const r37 = await app.setCount(37); // 首次展开到 37
    assert(r37 && r37.cancelled !== true, 'setCount(37) 未完成');
    const dom37 = measureDomErrors(app, app.getPlans());
    result.perf.dom37 = { maxErrorPx: Number(dom37.maxErr.toFixed(5)) };
    assert(dom37.maxErr <= TOL_PX, `37 点 DOM 最大误差 ${dom37.maxErr.toFixed(4)}px 超过 ${TOL_PX}px`);

    await monitor.waitForQuiet({ timeoutMs: 2500, quietMs: 300 });
    const longTasks = monitor.longTasksAtLeast(50);
    result.perf.fixed24to37 = {
      longTaskCount50: longTasks.length,
      allLongTasks: monitor.entries.map((e) => ({ durationMs: Number(e.duration.toFixed(2)), startTimeMs: Number(e.startTime.toFixed(1)) })),
      maxObservedTaskMs: Number(monitor.maxDurationMs.toFixed(2)),
      render24: { chunks: r24.chunkStats.length, maxChunkMs: Number(r24.maxChunkMs.toFixed(2)), workMs: Number(r24.workMs.toFixed(1)) },
      render37: { chunks: r37.chunkStats.length, maxChunkMs: Number(r37.maxChunkMs.toFixed(2)), workMs: Number(r37.workMs.toFixed(1)), wallMs: Number(r37.wallMs.toFixed(0)) },
    };
    monitor.stop();
    assert(longTasks.length === 0,
      `24→37 全过程出现 ${longTasks.length} 个 ≥50ms 长任务：${longTasks.map((e) => `${e.duration.toFixed(1)}ms`).join('；')}；全部记录 ${JSON.stringify(result.perf.fixed24to37.allLongTasks)}`);
    assert(r37.chunkStats.length >= 2, '37 个标记应被拆成多个任务块');
    assert(r37.maxChunkMs < 50, `最大块 ${r37.maxChunkMs}ms 不应达到 50ms`);
    return `长任务(≥50ms)=0，最长观测任务=${monitor.maxDurationMs.toFixed(1)}ms；` +
      `DOM 最大误差 24=${dom24.maxErr.toFixed(4)}px / 37=${dom37.maxErr.toFixed(4)}px；` +
      `24: ${r24.chunkStats.length} 块/最大 ${r24.maxChunkMs.toFixed(1)}ms；37: ${r37.chunkStats.length} 块/最大 ${r37.maxChunkMs.toFixed(1)}ms` +
      `\n24 端点样例：${dom24.rows.slice(0, 2).join(' | ')}`;
  });

  // ---------- 3. 浏览器内采样成本标定（信息项，不做机器相关硬断言） ----------
  addCase('性能模型：浏览器内单标记几何采样耗时标定（目标约 4ms）', () => {
    const { path, marks } = planMarks(24, DEFAULT_VIEW);
    for (let i = 0; i < 3; i += 1) sampleMarkGeometry(marks[i], path);
    const times = [];
    let sink = 0;
    for (let i = 0; i < 12; i += 1) {
      const t0 = performance.now();
      sink += sampleMarkGeometry(marks[i % marks.length], path).checksum;
      times.push(performance.now() - t0);
    }
    times.sort((a, b) => a - b);
    const avg = times.reduce((a, b) => a + b, 0) / times.length;
    result.perf.browserSampling = {
      iterations: SAMPLE_ITERATIONS,
      avgMs: Number(avg.toFixed(2)),
      medianMs: Number(times[6].toFixed(2)),
      maxMs: Number(times[times.length - 1].toFixed(2)),
      sink,
    };
    assert(Number.isFinite(sink));
    return `iterations=${SAMPLE_ITERATIONS} avg=${avg.toFixed(2)}ms median=${times[6].toFixed(2)}ms（题面基线约 4ms/标记）`;
  });

  // ---------- 4. 阳性对照：旧版同步路径必须复现 ≥50ms 长任务 ----------
  await addCaseAsync('阳性对照：旧版同步绘制 24/37 确实产生 ≥50ms 长任务（证明观测有效、故障真实）', async () => {
    const monitor = new LongTaskMonitor(window);
    monitor.start();

    monitor.clear();
    const legacy24 = await app.runLegacySync(24);
    await monitor.settle(400);
    const entries24 = monitor.entries.map((e) => Number(e.duration.toFixed(1)));
    const legacyLong24 = monitor.longTasksAtLeast(50).length;

    monitor.clear();
    const legacy37 = await app.runLegacySync(37);
    await monitor.settle(400);
    const entries37 = monitor.entries.map((e) => Number(e.duration.toFixed(1)));
    const legacyLong37 = monitor.longTasksAtLeast(50).length;
    monitor.stop();

    result.perf.legacyPositiveControl = {
      iterations: SAMPLE_ITERATIONS,
      legacy24WorkMs: Number(legacy24.workMs.toFixed(1)),
      legacy37WorkMs: Number(legacy37.workMs.toFixed(1)),
      longTasks24: entries24,
      longTasks37: entries37,
      ge50Count24: legacyLong24,
      ge50Count37: legacyLong37,
    };
    assert(legacyLong37 >= 1,
      `阳性对照失败：旧版同步 37 标记未产生 ≥50ms 长任务（work=${legacy37.workMs.toFixed(1)}ms，entries=${JSON.stringify(entries37)}），长任务度量或成本模型无效`);
    return `旧版24：采样+挂载 ${legacy24.workMs.toFixed(1)}ms，longtask=[${entries24.join(',')}]；` +
      `旧版37：${legacy37.workMs.toFixed(1)}ms，longtask=[${entries37.join(',')}]（应含 ≥50ms）`;
  });

  // ---------- 5. 独立倍率边界 DOM 精度 ----------
  await addCaseAsync('边界 DOM：scaleX=10/scaleY=2 下 37 标记，#30 恰在拐角且全点误差 ≤0.1px', async () => {
    const r = await app.setScales({ scaleX: 10, scaleY: 2 });
    assert(r && r.cancelled !== true, 'setScales 渲染未完成');
    const plans = app.getPlans();
    assert(plans.length === 37, `标记数 ${plans.length}`);
    assert(plans[30].atCorner, `N=37,sx=10,sy=2 时 #30 应在拐角，实际 segment=${plans[30].segment} arc=${plans[30].arc}`);
    const m = measureDomErrors(app, plans);
    result.perf.domExtremeScales = { maxErrorPx: Number(m.maxErr.toFixed(5)) };
    assert(m.maxErr <= TOL_PX, `极端倍率 DOM 最大误差 ${m.maxErr.toFixed(4)}px`);
    return `拐角 #30 计划=(${plans[30].x},${plans[30].y})；37 点最大 DOM 误差=${m.maxErr.toFixed(4)}px`;
  });

  // ---------- 6. 页面验收场景 API（与“运行验收场景”按钮同一逻辑） ----------
  await addCaseAsync('应用验收场景 API runAcceptanceScenario() 返回 ok=true（按钮同一逻辑）', async () => {
    const scenario = await app.runAcceptanceScenario();
    result.perf.appAcceptance = {
      ok: scenario.ok,
      longTaskCount: scenario.longTasks.length,
      maxObservedMs: Number(Math.max(0, ...scenario.entries.map((e) => e.duration)).toFixed(2)),
    };
    assert(scenario.ok === true, `runAcceptanceScenario 未通过：${JSON.stringify(scenario.longTasks.map((e) => Number(e.duration.toFixed(1))))}`);
    return scenario.ok ? '页面内验收横幅显示“验收通过”' : '验收场景返回失败';
  });

  // ---------- 7. 数量边界 ----------
  await addCaseAsync('数量边界：N=2 与 N=64 均可分块绘制且 DOM 点数正确', async () => {
    const r2 = await app.setCount(2);
    assert(r2 && app.getDotElements().length === 2, 'N=2 DOM 点数错误');
    const p2 = app.getPlans();
    assert(p2[0].atStart && p2[1].atEnd, 'N=2 两端错误');
    const r64 = await app.setCount(64);
    assert(r64 && app.getDotElements().length === 64, 'N=64 DOM 点数错误');
    assert(r64.chunkStats.length >= 2, 'N=64 应分块');
    return `N=2 → ${app.getDotElements().length} 点；N=64 → ${app.getDotElements().length} 点，${r64.chunkStats.length} 块，最大块 ${r64.maxChunkMs.toFixed(1)}ms`;
  });

  // 恢复默认视图与 24 标记，便于人工查看与入口截图
  await app.setScales({ scaleX: 6, scaleY: 5 });
  await app.setCount(24);

  // ---------- 汇总 ----------
  const failed = result.cases.filter((c) => !c.ok);
  result.ok = failed.length === 0 && result.perf.fixed24to37?.longTaskCount50 === 0;
  result.finishedAt = new Date().toISOString();
  result.done = true;
  summaryEl.className = `test-summary ${result.ok ? 'pass' : 'fail'}`;
  summaryEl.textContent = result.ok
    ? `全部 ${result.cases.length} 项浏览器测试通过 ✅　核心：24→37 长任务(≥50ms)=0、DOM 误差 ≤0.1px；阳性对照已复现旧版长任务`
    : `存在 ${failed.length} 项失败 ❌（共 ${result.cases.length} 项）`;
  perfEl.textContent = JSON.stringify(result.perf, null, 2);
  document.title = result.ok ? 'BROWSER_TESTS_PASS' : 'BROWSER_TESTS_FAIL';
  window.__BROWSER_TEST_RESULT__ = result;
  console.log('[browser-test] done', JSON.stringify({ ok: result.ok, cases: result.cases.length, failed: failed.map((f) => f.name) }));
}

main().catch((err) => {
  result.ok = false;
  result.done = true;
  result.fatal = String(err && err.stack ? err.stack : err);
  result.finishedAt = new Date().toISOString();
  summaryEl.className = 'test-summary fail';
  summaryEl.textContent = `测试脚本致命错误：${err && err.message ? err.message : err}`;
  perfEl.textContent = JSON.stringify(result.perf, null, 2) + `\n\nFATAL:\n${result.fatal}`;
  document.title = 'BROWSER_TESTS_FATAL';
  window.__BROWSER_TEST_RESULT__ = result;
  console.error('[browser-test] fatal', err);
});
