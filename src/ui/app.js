// 阅读器页面控制器：把 scenarios.js 的实验台接到 DOM。
// 页面按钮执行的场景与 tests/ 下自动化测试调用的是同一套运行器。

import {
  createLab,
  runScenario32,
  runScenario45Reverse,
  runNaiveComparison,
  sampleCanvasHexes,
} from '../lab/scenarios.js';
import { colorsClose } from '../frames/color.js';
import { FrameReader } from '../core/frame-reader.js';
import { BitmapRegistry } from '../core/bitmap-registry.js';

const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(window.location.search);

const els = {
  mainCanvas: $('main-canvas'),
  frameBadge: $('frame-badge'),
  statusDot: $('status-dot'),
  statusText: $('status-text'),
  targetSwatch: $('target-swatch'),
  targetColorText: $('target-color-text'),
  sampledSwatch: $('sampled-swatch'),
  sampledColorText: $('sampled-color-text'),
  colorMatch: $('color-match'),
  btnFirst: $('btn-first'),
  btnPrev: $('btn-prev'),
  range: $('range-frame'),
  btnNext: $('btn-next'),
  btnLast: $('btn-last'),
  btnPlay: $('btn-play'),
  selectCount: $('select-count'),
  btnScenario32: $('btn-scenario-32'),
  btnScenario45: $('btn-scenario-45'),
  report: $('scenario-report'),
  invariantBanner: $('invariant-banner'),
  statCurrent: $('stat-current'),
  statTarget: $('stat-target'),
  statHeld: $('stat-held'),
  holdBarFill: $('hold-bar-fill'),
  statPeak: $('stat-peak'),
  statCreated: $('stat-created'),
  statClosed: $('stat-closed'),
  statStale: $('stat-stale'),
  statNav: $('stat-nav'),
  statOrder: $('stat-order'),
  btnBaseline: $('btn-baseline'),
  naiveCanvas32: $('naive-canvas-32'),
  naiveCanvas45: $('naive-canvas-45'),
  naive32Held: $('naive-32-held'),
  naive32Result: $('naive-32-result'),
  naive45Held: $('naive-45-held'),
  naive45Result: $('naive-45-result'),
  selftestResult: $('selftest-result'),
};

const UI_TIMED_POLICY = { kind: 'timed', seed: 49568, minDelay: 55, maxDelay: 230 };
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const pad2 = (i) => String(i + 1).padStart(2, '0');

let lab = null;
let busy = false;
let baselineRunning = false;
let baselineRuns = [];
let rafQueued = false;
let playing = false;
let playToken = 0;
let orderKey = '';
let lastReport = null;

// 供无头核验脚本 / 控制台使用的稳定入口。
window.FrameReaderLab = {
  FrameReader,
  BitmapRegistry,
  get lab() {
    return lab;
  },
  runScenario: (kind) => runScenario(kind),
  runNodeEquivalentNote: '核心确定性测试见 tests/node-tests.mjs',
};

function escapeHtml(value) {
  return String(value)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

function setStatus(kind, text) {
  els.statusDot.className = `status-dot ${kind}`;
  els.statusText.textContent = text;
}

function setControlsDisabled(disabled) {
  for (const el of [
    els.btnFirst,
    els.btnPrev,
    els.btnNext,
    els.btnLast,
    els.btnPlay,
    els.range,
    els.selectCount,
    els.btnScenario32,
    els.btnScenario45,
  ]) {
    el.disabled = disabled;
  }
}

function scheduleRender() {
  if (rafQueued) return;
  rafQueued = true;
  requestAnimationFrame(() => {
    rafQueued = false;
    render();
  });
}

function renderOrderChips(order) {
  const currentIndex = lab && lab.reader.currentIndex;
  const key = `${order.join(',')}|${currentIndex}`;
  if (key === orderKey) return;
  orderKey = key;
  if (!order.length) {
    els.statOrder.innerHTML = '<span class="muted">尚无完成记录</span>';
    return;
  }
  els.statOrder.innerHTML = order
    .map(
      (index, seq) =>
        `<span class="order-chip ${index === currentIndex ? 'last' : ''}" ` +
        `title="第 ${seq + 1} 个完成：帧 ${pad2(index)}">${pad2(index)}</span>`
    )
    .join('');
}

function render() {
  if (!lab) return;
  const state = lab.reader.getState();
  const reg = state.registry;
  const cur = state.currentIndex;
  const tgt = state.targetIndex;

  els.frameBadge.textContent = `FRAME ${pad2(cur === null ? tgt ?? 0 : cur)} / ${String(
    lab.count
  ).padStart(2, '0')}`;
  els.statCurrent.textContent = cur === null ? '—' : pad2(cur);
  els.statTarget.textContent = tgt === null ? '—' : pad2(tgt);
  els.statHeld.textContent = String(reg.liveCount);
  els.statPeak.textContent = String(reg.peakLive);
  els.statCreated.textContent = String(reg.createdCount);
  els.statClosed.textContent = String(reg.closedCount);
  els.statStale.textContent = String(reg.staleClosedCount);
  els.statNav.textContent = `${state.stats.navigations} · 代次 ${state.navSeq}`;

  const pct = Math.min(100, (reg.liveCount / 2) * 100);
  els.holdBarFill.style.width = `${pct}%`;
  els.holdBarFill.classList.toggle('over', reg.liveCount > 2);

  const banner = els.invariantBanner;
  if (reg.peakLive > 2 || reg.liveCount > 2) {
    banner.className = 'invariant bad';
    banner.textContent = `不变量被破坏：峰值 ${reg.peakLive}，当前持有 ${reg.liveCount}（上限 2）`;
  } else if (state.activeDecodes > 0) {
    banner.className = 'invariant running';
    banner.textContent = `不变量保持中：峰值 ${reg.peakLive} ≤ 2；${state.activeDecodes} 个解码在途（未完成位图不计入持有）`;
  } else {
    banner.className = 'invariant ok';
    banner.textContent = `不变量成立：已完成位图持有 ${reg.liveCount}，过程峰值 ${reg.peakLive} ≤ 2`;
  }

  let samples = [];
  try {
    samples = sampleCanvasHexes(lab.canvas);
  } catch {
    samples = [];
  }
  const sampled = samples[0] ? samples[0].hex : null;
  if (sampled) {
    els.sampledSwatch.style.background = sampled;
    els.sampledColorText.textContent = sampled;
  }

  const refIndex = cur !== null ? cur : tgt;
  if (refIndex !== null && refIndex !== undefined && lab.frames[refIndex]) {
    const expected = lab.frames[refIndex].color;
    els.targetSwatch.style.background = expected;
    els.targetColorText.textContent = expected;
    if (sampled && cur !== null) {
      const ok = samples.every((s) => colorsClose(s.hex, expected, 4));
      els.colorMatch.className = `color-match ${ok ? 'ok' : 'bad'}`;
      els.colorMatch.textContent = ok ? '颜色一致 ✓' : '颜色不一致 ✗';
    } else {
      els.colorMatch.className = 'color-match pending';
      els.colorMatch.textContent = '解码中…';
    }
  }

  if (busy) {
    setStatus('loading', '场景运行中…');
  } else if (state.activeDecodes > 0) {
    setStatus('loading', `解码中（${state.activeDecodes} 在途）`);
  } else if (cur !== null) {
    setStatus('ready', `已呈现帧 ${pad2(cur)}`);
  } else {
    setStatus('loading', '准备中…');
  }

  if (document.activeElement !== els.range) {
    els.range.value = String(tgt === null ? 0 : tgt);
  }
  renderOrderChips(lab.decoder.completionOrder);
}

function reportCheck(ok, text) {
  return `<li><span class="${ok ? 'icon-ok' : 'icon-bad'}">${ok ? '✓' : '✗'}</span><span>${text}</span></li>`;
}

function renderReport(payload, running = false, error = null) {
  const box = els.report;
  if (error) {
    box.innerHTML =
      '<div class="report-head"><span class="report-title">场景执行异常</span>' +
      '<span class="verdict fail">ERROR</span></div>' +
      `<pre class="report-error">${escapeHtml(error && error.message ? error.message : String(error))}</pre>`;
    return;
  }
  if (running) {
    box.innerHTML =
      `<div class="report-head"><span class="report-title">${escapeHtml(payload.title)}</span>` +
      '<span class="verdict running">运行中</span></div>' +
      `<p class="muted small">${escapeHtml(payload.detail || '')}</p>`;
    return;
  }

  const report = payload;
  const m = report.memory;
  const title =
    report.scenario === 'sweep-32-timed-late'
      ? '场景 A · 连续跨过 32 帧'
      : report.scenario === 'reverse-45'
        ? '场景 B · 45 帧颠倒完成顺序'
        : `场景 · ${report.scenario}`;

  const checks = [
    reportCheck(
      report.currentIndex === report.expectedIndex,
      `最后画布属于最后一次定位：期望帧 ${pad2(report.expectedIndex)}，实际当前帧 ${
        report.currentIndex === null ? '—' : pad2(report.currentIndex)
      }`
    ),
    reportCheck(
      report.allSamplesMatch,
      `画布四角像素 = 目标色 ${report.expectedColor}（采样 ${report.paintedSamples.join(' / ')}）`
    ),
    reportCheck(m.peakHeld <= 2, `过程中已完成位图持有峰值 ${m.peakHeld} ≤ 2`),
    reportCheck(m.liveHeld <= 2, `结束时仍持有 ${m.liveHeld} 张（上限 2）`),
    reportCheck(
      m.staleClosed === report.count - 1,
      `迟到过期位图全部关闭：迟到丢弃 ${m.staleClosed} 张；累计创建 ${m.created} / close ${m.closed}`
    ),
  ];

  const orderHtml =
    report.completionOrder && report.completionOrder.length
      ? `<div class="order-line">完成顺序（帧号 1-based）：${escapeHtml(
          report.completionOrder.map((i) => pad2(i)).join(' → ')
        )}${report.completionReversed ? '　【已验证为颠倒顺序】' : ''}</div>`
      : '';

  box.innerHTML = `
    <div class="report-head">
      <span class="report-title">${escapeHtml(title)}</span>
      <span class="verdict ${report.pass ? 'pass' : 'fail'}">${
        report.pass ? '核验通过 PASS' : '核验未通过 FAIL'
      }</span>
    </div>
    <div class="report-grid">
      <div class="report-cell"><span class="k">最后定位 / 实际画布帧</span>
        <span class="v">${pad2(report.expectedIndex)} / ${report.currentIndex === null ? '—' : pad2(report.currentIndex)}</span></div>
      <div class="report-cell"><span class="k">目标颜色</span><span class="v">${escapeHtml(report.expectedColor)}</span></div>
      <div class="report-cell"><span class="k">持有 / 峰值（上限 2）</span><span class="v">${m.liveHeld} / ${m.peakHeld}</span></div>
      <div class="report-cell"><span class="k">创建 / 释放 / 迟到丢弃</span><span class="v">${m.created} / ${m.closed} / ${m.staleClosed}</span></div>
    </div>
    <ul class="report-checks">${checks.join('')}</ul>
    ${orderHtml}
  `;
}

async function mountLab(count, policy) {
  stopPlay();
  if (lab) {
    const old = lab;
    lab = null;
    try {
      await old.dispose();
    } catch (err) {
      console.warn('旧实验台释放失败', err);
    }
  }
  const canvas = els.mainCanvas;
  const newLab = await createLab({
    canvas,
    count,
    width: canvas.width,
    height: canvas.height,
    policy,
    onEvent: () => scheduleRender(),
  });
  newLab.registry.onEvent(() => scheduleRender());
  lab = newLab;
  els.range.max = String(count - 1);
  els.range.value = '0';
  orderKey = '';
  renderOrderChips([]);
  scheduleRender();
  return newLab;
}

function finishSelftest(kind, report, err) {
  const payload = err
    ? { status: 'fail', kind, error: String((err && err.message) || err) }
    : { status: report.pass ? 'pass' : 'fail', kind, report };
  window.__APP_SELFTEST__ = payload;
  els.selftestResult.hidden = false;
  els.selftestResult.textContent = `SELFTEST ${kind}: ${payload.status.toUpperCase()}`;
  document.body.dataset.selftestStatus = payload.status;
  if (params.get('selftest')) {
    document.title = `SELFTEST_${payload.status.toUpperCase()}_${kind.toUpperCase()}`;
  }
}

async function runScenario(kind) {
  if (busy) return null;
  busy = true;
  setControlsDisabled(true);
  setStatus('loading', '场景运行中…');
  try {
    if (kind === 'a32') {
      els.selectCount.value = '32';
      renderReport(
        {
          title: '场景 A · 连续跨过 32 帧',
          detail:
            '重新挂载 32 帧实验台：在同一突发中连续定位帧 01→32；每帧以确定性种子延迟 55–230ms 后完成真实 PNG 解码。',
        },
        true
      );
      await mountLab(32, UI_TIMED_POLICY);
      const report = await runScenario32(lab);
      lastReport = report;
      renderReport(report);
      els.range.value = '31';
      finishSelftest('a32', report);
      return report;
    }

    els.selectCount.value = '45';
    renderReport(
      {
        title: '场景 B · 45 帧颠倒完成顺序',
        detail:
          '重新挂载 45 帧实验台：突发连续定位帧 01→45 后，调度器按 45→01 的颠倒顺序逐个执行真实解码。',
      },
      true
    );
    await mountLab(45, { kind: 'manual-queue' });
    const report = await runScenario45Reverse(lab);
    lastReport = report;
    renderReport(report);
    els.range.value = '44';
    finishSelftest('b45', report);
    return report;
  } catch (err) {
    console.error('场景执行失败', err);
    renderReport(null, false, err);
    finishSelftest(kind, null, err);
    return null;
  } finally {
    busy = false;
    setControlsDisabled(false);
    scheduleRender();
  }
}

function stopPlay() {
  playing = false;
  playToken += 1;
  els.btnPlay.classList.remove('playing');
  els.btnPlay.textContent = '▶ 自动翻阅';
}

async function togglePlay() {
  if (busy || !lab) return;
  if (playing) {
    stopPlay();
    return;
  }
  playing = true;
  const token = (playToken += 1);
  els.btnPlay.classList.add('playing');
  els.btnPlay.textContent = '⏸ 暂停';
  while (playing && token === playToken && lab) {
    const current = lab.reader.targetIndex === null ? -1 : lab.reader.targetIndex;
    await lab.reader.goto((current + 1) % lab.count);
    await wait(420);
  }
  playing = false;
  els.btnPlay.classList.remove('playing');
  els.btnPlay.textContent = '▶ 自动翻阅';
}

function setNaiveRow(which, report, pendingText) {
  const heldEl = which === '32' ? els.naive32Held : els.naive45Held;
  const resultEl = which === '32' ? els.naive32Result : els.naive45Result;
  if (!report) {
    heldEl.textContent = '持有 0 张';
    resultEl.textContent = pendingText || '未运行';
    resultEl.className = 'naive-result muted';
    resultEl.style.color = '';
    return;
  }
  heldEl.textContent = `持有 ${report.memory.liveHeld} 张（峰值 ${report.memory.peakHeld}）`;
  resultEl.style.color = 'var(--fail)';
  resultEl.className = 'naive-result';
  if (which === '32') {
    resultEl.textContent = report.navigationWins
      ? `最终颜色正确（帧 32 = ${report.expectedColor}），但 ${report.memory.liveHeld} 张已完成位图全部滞留、close 数为 ${report.memory.closed}。`
      : '最终画面异常。';
  } else {
    resultEl.textContent =
      `最后定位帧 45（目标 ${report.expectedColor}），逆序完成后画布却被帧 ` +
      `${pad2(report.currentIndex === null ? 0 : report.currentIndex)}（采样 ${report.paintedColor}）` +
      ` 覆盖；${report.memory.liveHeld} 张位图全部滞留。`;
  }
}

async function runBaselineComparison() {
  if (baselineRunning) return;
  baselineRunning = true;
  els.btnBaseline.disabled = true;
  els.btnBaseline.textContent = '基线对照运行中…';
  try {
    for (const run of baselineRuns) {
      try {
        if (run.lab.reader && typeof run.lab.reader.releaseAll === 'function') {
          run.lab.reader.releaseAll('ui-rerun-cleanup');
        }
        await run.lab.dispose();
      } catch (err) {
        console.warn('清理旧基线失败', err);
      }
    }
    baselineRuns = [];
    setNaiveRow('32', null, '运行中（32 帧顺序完成）…');
    setNaiveRow('45', null, '运行中（45 帧逆序完成）…');

    const run32 = await runNaiveComparison(els.naiveCanvas32, 32, 'fifo');
    baselineRuns.push(run32);
    setNaiveRow('32', run32.report);

    const run45 = await runNaiveComparison(els.naiveCanvas45, 45, 'reverse');
    baselineRuns.push(run45);
    setNaiveRow('45', run45.report);
  } catch (err) {
    console.error('基线对照失败', err);
  } finally {
    baselineRunning = false;
    els.btnBaseline.disabled = false;
    els.btnBaseline.textContent = '运行基线对照（32-FIFO 与 45-逆序）';
  }
}

// ---------- 控件绑定 ----------
els.btnFirst.addEventListener('click', () => {
  if (!busy && lab) void lab.reader.goto(0);
});
els.btnLast.addEventListener('click', () => {
  if (!busy && lab) void lab.reader.goto(lab.count - 1);
});
els.btnPrev.addEventListener('click', () => {
  if (!busy && lab) void lab.reader.prev();
});
els.btnNext.addEventListener('click', () => {
  if (!busy && lab) void lab.reader.next();
});
els.range.addEventListener('input', (event) => {
  if (!busy && lab) void lab.reader.goto(Number(event.target.value));
});
els.btnPlay.addEventListener('click', togglePlay);
els.btnScenario32.addEventListener('click', () => void runScenario('a32'));
els.btnScenario45.addEventListener('click', () => void runScenario('b45'));
els.btnBaseline.addEventListener('click', () => void runBaselineComparison());

els.selectCount.addEventListener('change', async (event) => {
  if (busy) {
    event.target.value = String(lab ? lab.count : 32);
    return;
  }
  const count = Number(event.target.value);
  stopPlay();
  await mountLab(count, { kind: 'timed', seed: 49568 + count, minDelay: 40, maxDelay: 180 });
  void lab.reader.goto(0);
});

document.addEventListener('keydown', (event) => {
  const tag = (event.target.tagName || '').toLowerCase();
  if (tag === 'input' || tag === 'select' || tag === 'textarea' || event.target.isContentEditable) {
    return;
  }
  if (!lab || busy) return;
  if (event.key === 'ArrowLeft') {
    event.preventDefault();
    void lab.reader.prev();
  } else if (event.key === 'ArrowRight') {
    event.preventDefault();
    void lab.reader.next();
  } else if (event.key === 'Home') {
    event.preventDefault();
    void lab.reader.goto(0);
  } else if (event.key === 'End') {
    event.preventDefault();
    void lab.reader.goto(lab.count - 1);
  }
});

// ---------- 启动 ----------
async function init() {
  await mountLab(32, UI_TIMED_POLICY);
  void lab.reader.goto(0);

  const selftest = params.get('selftest');
  if (selftest === 'a32' || selftest === 'b45') {
    window.__APP_SELFTEST__ = { status: 'running', kind: selftest };
    await runScenario(selftest === 'a32' ? 'a32' : 'b45');
  }
}

init().catch((err) => {
  console.error('阅读器初始化失败', err);
  setStatus('error', '初始化失败：请通过本地 HTTP 静态服务打开本页');
  els.report.innerHTML =
    '<div class="report-error">初始化失败：' +
    escapeHtml((err && err.message) || String(err)) +
    '。ES Modules 需经 http://127.0.0.1 静态服务访问，不能直接 file:// 打开。</div>';
});
