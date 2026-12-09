// tests/diag.js — 临时诊断：在真实 Chrome 中测量采样成本、分块与 LongTask 的时间相关性。
// 由 tests/browser-diag.test.js（CDP）驱动；不是正式测试套件的一部分。
import { mountGaugeApp } from '../js/app.js';
import { LongTaskMonitor } from '../js/longtask-monitor.js';
import { planMarks, sampleMarkGeometry, DEFAULT_VIEW } from '../js/geometry.js';

const params = new URLSearchParams(location.search);
const ITER = Number(params.get('iter') || 6000);

const diag = {
  done: false,
  fatal: null,
  iter: ITER,
  env: {
    ua: navigator.userAgent,
    hardwareConcurrency: navigator.hardwareConcurrency,
    deviceMemory: navigator.deviceMemory,
    dpr: window.devicePixelRatio,
    viewport: `${window.innerWidth}x${window.innerHeight}`,
    yieldKind: typeof globalThis.scheduler?.yield === 'function'
      ? 'scheduler.yield'
      : (typeof MessageChannel !== 'undefined' ? 'MessageChannel' : 'setTimeout'),
  },
  benchmarks: {},
  scenario: null,
  correlation: [],
};
window.__DIAG_RESULT__ = diag;

function fmt(n) { return Number(n).toFixed(2); }

async function main() {
  const { path, marks } = planMarks(37, DEFAULT_VIEW);

  // 1) 不同迭代数下的真实单标记采样耗时（含 JIT 预热）
  for (const iter of [2000, 6000, 12000, 52000]) {
    sampleMarkGeometry(marks[0], path, iter); // 预热
    const rounds = [];
    for (let r = 0; r < 3; r += 1) {
      const t0 = performance.now();
      sampleMarkGeometry(marks[r + 1], path, iter);
      rounds.push(performance.now() - t0);
    }
    const avg = rounds.reduce((a, b) => a + b, 0) / rounds.length;
    diag.benchmarks[iter] = {
      roundsMs: rounds.map(fmt),
      avgMs: fmt(avg),
      msPer1000: fmt((avg / iter) * 1000),
    };
  }

  // 2) 用指定迭代数挂载真实应用并跑 24 → 37
  const app = mountGaugeApp(document.getElementById('app'), { autoOpen: false, sampleIterations: ITER });
  const monitor = new LongTaskMonitor(window);
  monitor.start();

  const t0 = performance.now();
  const r24 = await app.openLayer(24);
  await new Promise((resolve) => setTimeout(resolve, 80));
  const r37 = await app.setCount(37);
  await monitor.waitForQuiet({ timeoutMs: 2500, quietMs: 300 });
  const elapsed = performance.now() - t0;

  const allChunks = [
    ...(r24?.chunkStats || []).map((c) => ({ ...c, phase: 'open24' })),
    ...(r37?.chunkStats || []).map((c) => ({ ...c, phase: 'expand37' })),
  ];
  const topChunks = allChunks
    .slice()
    .sort((a, b) => b.durationMs - a.durationMs)
    .slice(0, 8)
    .map((c) => ({ phase: c.phase, index: c.index, items: c.items, partial: !!c.partial, durationMs: fmt(c.durationMs), startMs: fmt(c.startMs), endMs: fmt(c.endMs) }));

  // 3) LongTask 与调度块的时间区间相关性（同一 performance 时间轴）
  diag.correlation = monitor.entries.map((e) => {
    const ltStart = e.startTime;
    const ltEnd = e.startTime + e.duration;
    const overlaps = allChunks
      .filter((c) => c.endMs > ltStart && c.startMs < ltEnd)
      .map((c) => ({ phase: c.phase, idx: c.index, chunkMs: fmt(c.durationMs), start: fmt(c.startMs), end: fmt(c.endMs), items: c.items }));
    return { ltStart: fmt(ltStart), ltDuration: fmt(e.duration), ltEnd: fmt(ltEnd), matchedChunks: overlaps };
  });

  diag.scenario = {
    elapsedMs: fmt(elapsed),
    longTaskCount50: monitor.longTasksAtLeast(50).length,
    allLongTasks: monitor.entries.map((e) => ({ start: fmt(e.startTime), dur: fmt(e.duration) })),
    render24: { chunks: r24?.chunkStats?.length, maxChunkMs: fmt(r24?.maxChunkMs || 0), workMs: fmt(r24?.workMs || 0) },
    render37: { chunks: r37?.chunkStats?.length, maxChunkMs: fmt(r37?.maxChunkMs || 0), workMs: fmt(r37?.workMs || 0), wallMs: fmt(r37?.wallMs || 0) },
    topChunks,
  };

  diag.done = true;
  const out = document.getElementById('diag-out');
  out.textContent = JSON.stringify(diag, null, 2);
  document.title = 'DIAG_DONE';
  window.__DIAG_RESULT__ = diag;
  console.log('[diag] done', JSON.stringify(diag.scenario));
}

main().catch((err) => {
  diag.fatal = String(err && err.stack ? err.stack : err);
  diag.done = true;
  document.getElementById('diag-out').textContent = 'FATAL\n' + diag.fatal + '\n' + JSON.stringify(diag, null, 2);
  document.title = 'DIAG_FATAL';
  window.__DIAG_RESULT__ = diag;
});
