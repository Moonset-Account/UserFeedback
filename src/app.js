/**
 * 浏览器入口逻辑：
 *  - 在纯净的 #scene-canvas 上绘制合成场景（标注只画在 #overlay-canvas）；
 *  - 运行题面场景 A/B、手动批次与单点检视，调用共享核心 sampleColors；
 *  - 用独立的 1×1 getImageData 逐点核验真实画布结果；
 *  - 渲染指标卡、三读法对比、按点击顺序的 RGBA 表；
 *  - 运行与 Node 同源的测试套件 + 浏览器真实 Canvas 核验并渲染报告。
 */

import { createHarness } from '../tests/harness.js';
import { registerSuite } from '../tests/suite.js';
import {
  sampleColors,
  createCountingReader,
  checkBudget,
  groupClickBands,
  bandIndexByClick,
  sampleWholeCanvas,
  samplePerClick,
  resultsEqual,
} from './sampler.js';
import { drawSceneToContext, LAYERS, SIZE } from './scene.js';
import { SCENARIO_A, SCENARIO_B } from './fixtures.js';
import { runBrowserLiveChecks } from './browser-checks.js';

const $ = (id) => document.getElementById(id);

const sceneCanvas = $('scene-canvas');
const overlayCanvas = $('overlay-canvas');
const stage = $('canvas-stage');
const tooltip = $('canvas-tooltip');

// willReadFrequently 提示浏览器这是读回密集型画布。
const sceneCtx = sceneCanvas.getContext('2d', { willReadFrequently: true });
const overlayCtx = overlayCanvas.getContext('2d');
drawSceneToContext(sceneCtx, LAYERS);

function cssColor(c) {
  return `rgba(${c.r}, ${c.g}, ${c.b}, ${c.a / 255})`;
}

function escapeHtml(value) {
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

/* 画层清单 */
$('layer-list').innerHTML = LAYERS.map(
  (l) => `
  <li>
    <span class="swatch" style="background:${cssColor(l.color)}"></span>
    <code>${l.id}</code>
    <span>${escapeHtml(l.name)}</span>
    <span class="muted">rect(${l.x}, ${l.y}, ${l.w}, ${l.h})</span>
  </li>`
).join('');

/* 初始基线单元格状态 */
for (const id of ['cmp-whole-ok', 'cmp-per-ok', 'cmp-opt-ok']) {
  const el = $(id);
  el.className = 'pending-text';
  el.textContent = '待运行';
}

const ui = {
  manual: [],
  clickMode: false,
  markers: [],
  rects: [],
  overlayKind: 'none', // 'batch' | 'manual' | 'single' | 'none'
};

/* ---------------- 坐标映射与覆盖层绘制 ---------------- */

function eventToCoord(event) {
  const rect = sceneCanvas.getBoundingClientRect();
  const x = Math.floor(((event.clientX - rect.left) / rect.width) * SIZE);
  const y = Math.floor(((event.clientY - rect.top) / rect.height) * SIZE);
  return {
    x: Math.min(SIZE - 1, Math.max(0, x)),
    y: Math.min(SIZE - 1, Math.max(0, y)),
  };
}

function drawHaloText(ctx, text, x, y) {
  ctx.lineWidth = 2.6;
  ctx.strokeStyle = 'rgba(255,255,255,0.92)';
  ctx.strokeText(text, x, y);
  ctx.fillStyle = '#20242e';
  ctx.fillText(text, x, y);
}

function drawOverlay() {
  overlayCtx.clearRect(0, 0, SIZE, SIZE);
  const showRects = $('chk-show-rects').checked;
  const showLabels = $('chk-show-labels').checked;

  if (showRects) {
    ui.rects.forEach((r, i) => {
      overlayCtx.fillStyle = 'rgba(245, 166, 35, 0.16)';
      overlayCtx.fillRect(r.x, r.y, r.w, r.h);
      overlayCtx.lineWidth = 1;
      overlayCtx.strokeStyle = 'rgba(196, 110, 0, 0.95)';
      overlayCtx.strokeRect(r.x + 0.5, r.y + 0.5, Math.max(1, r.w - 1), Math.max(1, r.h - 1));

      const tag = `R${i + 1} ${r.w}×${r.h}`;
      overlayCtx.font = '8px ui-monospace, SFMono-Regular, Menlo, monospace';
      const tagX = r.x + 1;
      const tagY = r.y >= 12 ? r.y - 2.5 : r.y + 9.5;
      drawHaloText(overlayCtx, tag, tagX, tagY);
    });
  }

  ui.markers.forEach((c, i) => {
    overlayCtx.beginPath();
    overlayCtx.arc(c.x + 0.5, c.y + 0.5, 2.5, 0, Math.PI * 2);
    overlayCtx.fillStyle = 'rgba(255, 255, 255, 0.95)';
    overlayCtx.fill();
    overlayCtx.lineWidth = 1.3;
    overlayCtx.strokeStyle = '#d32f2f';
    overlayCtx.stroke();

    if (showLabels) {
      overlayCtx.font = 'bold 7.5px ui-monospace, SFMono-Regular, Menlo, monospace';
      drawHaloText(overlayCtx, String(i + 1), c.x + 3.4, c.y - 2.4);
    }
  });
}

/* 鼠标移动像素检视（独立 1×1 读取，不经过批次计数） */
let tooltipRaf = 0;
let lastPointerEvent = null;
stage.addEventListener('mousemove', (event) => {
  lastPointerEvent = event;
  if (tooltipRaf) return;
  tooltipRaf = requestAnimationFrame(() => {
    tooltipRaf = 0;
    if (!lastPointerEvent) return;
    const c = eventToCoord(lastPointerEvent);
    const d = sceneCtx.getImageData(c.x, c.y, 1, 1).data;
    tooltip.hidden = false;
    tooltip.innerHTML =
      `<span class="swatch-inline" style="background:rgb(${d[0]},${d[1]},${d[2]})"></span>` +
      `(${c.x}, ${c.y}) &nbsp;RGBA ${d[0]}, ${d[1]}, ${d[2]}, ${d[3]}`;
    const stageRect = stage.getBoundingClientRect();
    const px = lastPointerEvent.clientX - stageRect.left;
    const py = lastPointerEvent.clientY - stageRect.top;
    const flipX = px > stageRect.width - 170;
    const flipY = py > stageRect.height - 40;
    tooltip.style.left = `${px}px`;
    tooltip.style.top = `${py}px`;
    tooltip.style.transform =
      `translate(${flipX ? 'calc(-100% - 12px)' : '12px'}, ${flipY ? 'calc(-100% - 12px)' : '12px'})`;
  });
});
stage.addEventListener('mouseleave', () => {
  tooltip.hidden = true;
});

/* ---------------- 批次运行与面板渲染 ---------------- */

function setBadge(el, state, text) {
  el.className = `badge ${state}`;
  el.textContent = text;
}

function setCellOk(el, ok) {
  el.className = ok ? 'ok-text' : 'bad-text';
  el.textContent = ok ? '一致' : '不一致';
}

/** 用独立的逐点 1×1 真实画布读取核验取样结果（不计入取样器回读指标）。 */
function verifyAgainstCanvas(coords, results) {
  const perIndex = new Array(coords.length).fill(true);
  const firstBad = [];
  let mismatches = 0;
  for (let i = 0; i < coords.length; i += 1) {
    const c = coords[i];
    const d = sceneCtx.getImageData(c.x, c.y, 1, 1).data;
    const r = results[i];
    const ok = r.r === d[0] && r.g === d[1] && r.b === d[2] && r.a === d[3];
    perIndex[i] = ok;
    if (!ok) {
      mismatches += 1;
      if (firstBad.length < 3) {
        firstBad.push({ index: i, x: c.x, y: c.y, got: [r.r, r.g, r.b, r.a], want: [d[0], d[1], d[2], d[3]] });
      }
    }
  }
  return { mismatches, perIndex, firstBad };
}

function renderResultTable(out, verified) {
  const tbody = $('rgba-tbody');
  const MAX_ROWS = 200;
  const rows = out.results.slice(0, MAX_ROWS).map((r, i) => {
    const ok = verified.perIndex[i];
    return `
      <tr>
        <td>${i + 1}</td>
        <td>(${r.x}, ${r.y})<span class="color-chip" style="background:rgb(${r.r},${r.g},${r.b})"></span></td>
        <td>B${String((ui.bandOf[i] ?? -1) + 1).padStart(2, '0')}</td>
        <td>${r.r}</td>
        <td>${r.g}</td>
        <td>${r.b}</td>
        <td>${r.a}</td>
        <td class="${ok ? 'match-yes' : 'match-no'}">${ok ? '一致' : '不一致'}</td>
      </tr>`;
  }).join('');
  const truncated =
    out.results.length > MAX_ROWS
      ? `<tr class="truncated-note"><td colspan="8">表格仅渲染前 ${MAX_ROWS} 行；全部 ${out.results.length} 条均已逐点核验，汇总见上方核验行与下方测试报告。</td></tr>`
      : '';
  tbody.innerHTML = rows + truncated;
}

let runSeq = 0;

function runBatch(coords, label, kind = 'batch') {
  const seq = ++runSeq;
  const counter = createCountingReader(sceneCtx);
  const started = performance.now();
  const out = sampleColors(coords, counter);
  const ms = performance.now() - started;

  const verified = verifyAgainstCanvas(coords, out.results);
  const bands = groupClickBands(coords);
  ui.bandOf = bandIndexByClick(coords);
  const budget = checkBudget(out);

  if (seq !== runSeq) return; // 理论上同步执行，保留序号位以防未来异步化

  /* 指标卡 */
  $('m-clicks').textContent = String(coords.length);
  $('m-bands').textContent = String(bands.length);
  $('m-calls').textContent = String(out.calls);
  $('m-area').textContent = String(out.area);
  setBadge($('badge-calls'), budget.withinCalls ? 'pass' : 'fail', budget.withinCalls ? '通过' : '超限');
  setBadge($('badge-area'), budget.withinArea ? 'pass' : 'fail', budget.withinArea ? '通过' : '超限');
  $('m-calls-card').classList.toggle('pass', budget.withinCalls);
  $('m-calls-card').classList.toggle('fail', !budget.withinCalls);
  $('m-area-card').classList.toggle('pass', budget.withinArea);
  $('m-area-card').classList.toggle('fail', !budget.withinArea);

  const allMatch = verified.mismatches === 0;
  const verifyLine = $('verify-line');
  verifyLine.className = `verify-line ${allMatch ? 'pass' : 'fail'}`;
  verifyLine.textContent = allMatch
    ? `✓ 返回 ${coords.length} 个 RGBA 与真实画布逐点一致，点击顺序保持不变；重复点击复用同一回读数据。`
    : `✗ 发现 ${verified.mismatches} 处不一致：${escapeHtml(JSON.stringify(verified.firstBad))}`;
  $('timing-line').textContent =
    `取样器耗时 ${ms.toFixed(2)} ms ｜ 计数回读 ${counter.callCount} 次 / ${counter.area} px（与返回指标一致）`;

  /* 两种基线对照（各自独立计数，仅作成本对比实验） */
  const whole = sampleWholeCanvas(coords, createCountingReader(sceneCtx));
  const perClick = samplePerClick(coords, createCountingReader(sceneCtx));
  setCellOk($('cmp-whole-ok'), resultsEqual(whole.results, out.results));
  setCellOk($('cmp-per-ok'), resultsEqual(perClick.results, out.results));
  setCellOk($('cmp-opt-ok'), allMatch);
  $('cmp-per-call').textContent = String(perClick.calls);
  $('cmp-per-area').textContent = String(perClick.area);
  $('cmp-opt-call').textContent = String(out.calls);
  $('cmp-opt-area').textContent = String(out.area);
  const saving = ((1 - out.area / (SIZE * SIZE)) * 100).toFixed(3);
  $('compare-saving').textContent =
    `本方案回读面积 ${out.area} px，相对整画布回读 65536 px 减少 ${saving}%；` +
    `相对逐点读法（${perClick.calls} 次调用 / ${perClick.area} px）调用减少 ${perClick.calls - out.calls} 次、面积减少 ${perClick.area - out.area} px。` +
    `基线读取为独立对照实验，不计入本方案指标。`;

  $('result-meta').textContent =
    `${label} ｜ 矩形规划：${out.rects
      .map((r, i) => `R${i + 1}[${r.x},${r.y},${r.w}×${r.h}]`)
      .join(' ')}`;

  renderResultTable(out, verified);

  ui.markers = coords.slice();
  ui.rects = out.rects;
  ui.overlayKind = kind;
  drawOverlay();
}

/* ---------------- 事件绑定 ---------------- */

function markScenarioButton(which) {
  $('btn-scenario-a').classList.toggle('active', which === 'a');
  $('btn-scenario-b').classList.toggle('active', which === 'b');
}

$('btn-scenario-a').addEventListener('click', () => {
  markScenarioButton('a');
  runBatch(SCENARIO_A.coords, SCENARIO_A.title, 'batch');
});
$('btn-scenario-b').addEventListener('click', () => {
  markScenarioButton('b');
  runBatch(SCENARIO_B.coords, SCENARIO_B.title, 'batch');
});

$('chk-show-labels').addEventListener('change', drawOverlay);
$('chk-show-rects').addEventListener('change', drawOverlay);

$('chk-click-mode').addEventListener('change', (event) => {
  ui.clickMode = event.target.checked;
  stage.classList.toggle('click-mode', ui.clickMode);
});

sceneCanvas.addEventListener('click', (event) => {
  const c = eventToCoord(event);
  if (ui.clickMode) {
    ui.manual.push(c);
    $('manual-count').textContent = String(ui.manual.length);
    $('btn-sample-manual').disabled = ui.manual.length === 0;
    ui.markers = ui.manual.slice();
    ui.rects = [];
    ui.overlayKind = 'manual';
    drawOverlay();
  } else {
    runBatch([c], `单点检视 (${c.x}, ${c.y})`, 'single');
  }
});

$('btn-sample-manual').addEventListener('click', () => {
  if (ui.manual.length === 0) return;
  markScenarioButton(null);
  runBatch(ui.manual.slice(), `手动批次 · ${ui.manual.length} 点`, 'manual');
});

$('btn-clear-manual').addEventListener('click', () => {
  ui.manual = [];
  $('manual-count').textContent = '0';
  $('btn-sample-manual').disabled = true;
  if (ui.overlayKind === 'manual') {
    ui.markers = [];
    ui.rects = [];
    ui.overlayKind = 'none';
    drawOverlay();
  }
});

$('btn-clear-overlay').addEventListener('click', () => {
  ui.markers = [];
  ui.rects = [];
  ui.overlayKind = 'none';
  drawOverlay();
});

/* ---------------- 自动化测试报告 ---------------- */

async function runAllTests() {
  const list = $('test-list');
  const summary = $('test-summary');
  const rerun = $('btn-rerun-tests');
  rerun.disabled = true;
  summary.className = 'test-summary pending';
  summary.textContent = '测试运行中…';
  list.innerHTML =
    '<li class="test-item"><span class="icon">…</span><div><span class="t-name">正在运行同源核心套件与浏览器真实 Canvas 核验…</span></div></li>';

  const h = createHarness();
  registerSuite(h);
  const core = await h.run();

  let liveChecks = [];
  let liveError = null;
  try {
    const live = runBrowserLiveChecks(sceneCanvas);
    liveChecks = live.checks;
  } catch (err) {
    liveError = err;
  }

  const items = [
    ...core.results.map((r) => ({
      name: `[核心套件] ${r.name}`,
      ok: r.ok,
      detail: r.ok ? `通过（${r.ms}ms）` : `${r.error}\n${r.stack || ''}`,
    })),
    ...(liveError
      ? [{
          name: '[浏览器核验] 真实 Canvas 核验执行异常',
          ok: false,
          detail: String((liveError && liveError.stack) || liveError),
        }]
      : liveChecks.map((c) => ({ name: `[浏览器核验] ${c.name}`, ok: c.ok, detail: c.detail }))),
  ];

  list.innerHTML = items
    .map(
      (it) => `
      <li class="test-item ${it.ok ? 'pass' : 'fail'}">
        <span class="icon">${it.ok ? '✓' : '✗'}</span>
        <div>
          <span class="t-name">${escapeHtml(it.name)}</span>
          <span class="t-detail">${escapeHtml(it.detail || '')}</span>
        </div>
      </li>`
    )
    .join('');

  const corePass = core.pass;
  const coreTotal = core.total;
  const livePass = liveChecks.filter((c) => c.ok).length;
  const liveTotal = liveChecks.length + (liveError ? 1 : 0);
  const failCount = core.fail + (liveError ? 1 : liveChecks.filter((c) => !c.ok).length);
  const passCount = corePass + livePass;
  const totalCount = coreTotal + liveTotal;

  summary.className = `test-summary ${failCount === 0 ? 'pass' : 'fail'}`;
  summary.textContent =
    failCount === 0
      ? `全部通过：${passCount}/${totalCount}（核心套件 ${corePass}/${coreTotal}，真实浏览器 Canvas 核验 ${livePass}/${liveTotal}）`
      : `存在失败：通过 ${passCount}/${totalCount}，失败 ${failCount}`;
  document.title = `SELFTEST ${failCount === 0 ? 'PASS' : 'FAIL'} ${passCount}/${totalCount}`;

  let marker = document.getElementById('selftest-summary');
  if (!marker) {
    marker = document.createElement('div');
    marker.id = 'selftest-summary';
    marker.hidden = true;
    document.body.appendChild(marker);
  }
  marker.dataset.pass = String(passCount);
  marker.dataset.fail = String(failCount);
  marker.dataset.total = String(totalCount);
  window.__SELFTEST__ = { core, liveChecks, liveError: liveError ? String(liveError) : null };
  rerun.disabled = false;
}

$('btn-rerun-tests').addEventListener('click', runAllTests);

/* ---------------- 启动：自动运行场景 A + 全部测试 ---------------- */
drawOverlay();
markScenarioButton('a');
runBatch(SCENARIO_A.coords, SCENARIO_A.title, 'batch');
runAllTests();
