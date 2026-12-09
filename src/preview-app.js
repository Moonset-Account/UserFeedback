/**
 * 预览应用控制器：绑定 index.html 控件，驱动 PlateLibrary + runPatrol，
 * 维护题面要求的重建计数与核验面板，并暴露 window.FilmPreview 供
 * 浏览器自测（src/selftest.js）与人工控制台使用。
 */

import * as core from './plate-core.js';
import {
  PlateLibrary,
  renderExportCanvas,
  assertCalibrationRectPixels,
  samplePixel,
  colorDistance,
  paintStats,
} from './plate-render.js';
import { runBrowserSelfTests } from './selftest.js';

const {
  PLATE_SIZES,
  EXPORT_SCALES,
  CANONICAL_TOTAL,
  EXTENDED_TOTAL,
  runPatrol,
  buildPatrolRecords,
  computeStageGeometry,
  calibrationStageRect,
  rectInsideStage,
  calibrationCssRect,
  formatPx,
} = core;

const qs = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
const SELFTEST_MODE = params.get('selftest') === '1';

const state = {
  total: CANONICAL_TOTAL,
  scale: 1.5,
  zoom: 6,
  speedMs: 80,
  running: false,
  activeSize: { ...PLATE_SIZES.initial },
  geometry: null,
  transformWrites: 0,
  translations: 0,
  lastRun: null,
};

const library = new PlateLibrary();
const motion = qs('motion');
const stage = qs('stage');
const eventLog = qs('eventLog');
const recordBody = qs('recordTableBody');

/* ---------------- 舞台与表面 ---------------- */

function applyStageGeometry(total) {
  const geo = computeStageGeometry(buildPatrolRecords(total));
  state.geometry = geo;
  stage.style.width = `${geo.width}px`;
  stage.style.height = `${geo.height}px`;
  motion.style.left = `${geo.anchorX}px`;
  motion.style.top = `${geo.anchorY}px`;
  qs('stageSizeReadout').textContent = `舞台 ${geo.width}×${geo.height} CSS px · 锚点 (${geo.anchorX}, ${geo.anchorY})`;
  return geo;
}

function logEvent(kind, text) {
  const li = document.createElement('li');
  li.className = `log-line log-${kind}`;
  const time = new Date().toLocaleTimeString('zh-CN', { hour12: false });
  li.innerHTML = `<span class="log-time">${time}</span><span class="log-tag">${kind === 'rebuild' ? '重建' : kind === 'move' ? '平移' : '事件'}</span><span class="log-text"></span>`;
  li.querySelector('.log-text').textContent = text;
  eventLog.prepend(li);
  while (eventLog.children.length > 80) eventLog.lastChild.remove();
}

function showSize(size, { reason } = {}) {
  const before = library.buildCount;
  const entry = library.get(size); // 命中缓存时不会重建
  if (entry.canvas.parentElement !== motion) motion.appendChild(entry.canvas);
  for (const canvas of motion.querySelectorAll('canvas.plate-canvas')) {
    canvas.style.display = canvas === entry.canvas ? 'block' : 'none';
  }
  motion.style.width = `${size.width}px`;
  motion.style.height = `${size.height}px`;
  state.activeSize = { ...size };
  qs('currentSize').textContent = `${size.width}×${size.height} CSS px`;
  if (library.buildCount > before) {
    const ev = library.builds[library.builds.length - 1];
    logEvent('rebuild',
      `底片表面重建并重绘 #${ev.seq}：${reason || '尺寸变化'} → ${ev.key}（位图 ${ev.backingWidth}×${ev.backingHeight}）`);
    updateBuildPanel();
  }
  refreshCalibrationReadout();
  return entry;
}

function updateBuildPanel() {
  qs('buildCount').textContent = String(library.buildCount);
  const badge = qs('buildBadge');
  const ok = library.buildCount <= 2;
  badge.dataset.state = ok ? 'pass' : 'fail';
  badge.textContent = ok ? `预算通过（≤2，实际 ${library.buildCount}）` : `超预算（${library.buildCount} > 2）`;
}

function refreshCalibrationReadout() {
  const size = state.activeSize;
  const entry = library.get(size);
  const rect = calibrationCssRect(size.width, size.height);
  const sx = entry.canvas.width / size.width;
  const sy = entry.canvas.height / size.height;
  const cx = Math.round((rect.x + rect.w / 2) * sx);
  const cy = Math.round((rect.y + rect.h / 2) * sy);
  const px = samplePixel(entry.canvas, cx, cy);
  const dist = colorDistance(px);
  const swatch = qs('calSwatch');
  swatch.style.background = `rgb(${px.r},${px.g},${px.b})`;
  swatch.title = `采样点 (${cx},${cy}) 设备像素`;
  qs('calSampleText').textContent =
    `屏幕底板采样 rgb(${px.r},${px.g},${px.b}) · 与校准色 Δ=${dist} · 透明度 ${px.a}`;
}

/* ---------------- 记录表 ---------------- */

function resetRecordTable() {
  recordBody.innerHTML = '';
}

function appendRecordRow(r) {
  const tr = document.createElement('tr');
  tr.dataset.index = String(r.index);
  const patch = state.geometry ? calibrationStageRect(r, state.geometry) : null;
  const inside = patch ? rectInsideStage(patch, state.geometry) : true;
  tr.className = inside ? 'row-ok' : 'row-bad';
  tr.innerHTML = `
    <td>${r.index}</td>
    <td>${r.deltaQ > 0 ? '+' : ''}${r.deltaQ}Q</td>
    <td>${formatPx(r.xPx)}</td>
    <td>${r.width}×${r.height}</td>
    <td class="corner-cell">${inside ? '完整 ✓' : '越界 ✗'}</td>`;
  recordBody.appendChild(tr);
  return tr;
}

function markCurrentRow(index) {
  for (const tr of recordBody.querySelectorAll('tr.current')) tr.classList.remove('current');
  const tr = recordBody.querySelector(`tr[data-index="${index}"]`);
  if (tr) {
    tr.classList.add('current');
    tr.scrollIntoView({ block: 'nearest' });
  }
}

/* ---------------- 场景执行 ---------------- */

function setStatus(text, kind = 'idle') {
  const el = qs('runStatus');
  el.textContent = text;
  el.dataset.state = kind;
}

async function runScenario(options = {}) {
  const { total = state.total, instant = false } = options;
  if (state.running) return { skipped: true };
  state.running = true;
  state.total = total;
  state.translations = 0;
  state.transformWrites = 0;
  qs('translationCount').textContent = '0';
  qs('transformWrites').textContent = '0';
  resetRecordTable();
  applyStageGeometry(total);
  motion.style.transform = 'translate3d(0px, 0px, 0px)';
  setStatus(`巡看中：${total} 次平移`, 'running');
  qs('currentPhase').textContent = '初次尺寸 31×17';
  qs('currentX').textContent = '0.00px';
  updateBuildPanel();

  // 中点必须在驱动循环之前算出：onMove 闭包在 runPatrol 执行期间就要用到，
  // 不能从 await 之后的返回值里解构（会触发 const 暂时性死区）。
  const changeAfter = core.changeAfterFor(total);
  const speed = instant ? 0 : state.speedMs;
  const sleep = speed === 0 ? () => Promise.resolve() : () => new Promise((r) => setTimeout(r, speed));
  let lastRecord = null;

  try {
    const { records } = await runPatrol({
      total,
      sleep,
      onStart: (size) => {
        showSize(size, { reason: '初次出现' });
        logEvent('info', `预览初次出现：底片 ${size.width}×${size.height}，开始 ${total} 次水平平移`);
      },
      onResize: (size, meta) => {
        qs('currentPhase').textContent = `中途改尺寸 → ${size.width}×${size.height}（第 ${meta.afterRecord} 次平移后）`;
        showSize(size, { reason: '巡看中途一次尺寸改变' });
        logEvent('info', `第 ${meta.afterRecord} 次平移后尺寸改为 ${size.width}×${size.height}，继续剩余平移`);
      },
      onMove: (r) => {
        lastRecord = r;
        motion.style.transform = `translate3d(${r.xPx}px, 0px, 0px)`;
        state.transformWrites += 1;
        state.translations += 1;
        qs('transformWrites').textContent = String(state.transformWrites);
        qs('translationCount').textContent = String(state.translations);
        qs('currentX').textContent = formatPx(r.xPx);
        const row = appendRecordRow(r);
        markCurrentRow(r.index);
        if (r.index === changeAfter + 1) {
          qs('currentPhase').textContent = `已改为 36×15，继续巡看（第 ${r.index}/${total} 次）`;
        }
        // 校准角实时包含状态
        if (state.geometry) {
          const patch = calibrationStageRect(r, state.geometry);
          const inside = rectInsideStage(patch, state.geometry);
          qs('cornerStatus').textContent =
            `第 ${r.index} 条：校准角矩形 (${patch.x.toFixed(2)},${patch.y.toFixed(0)}) ${patch.w}×${patch.h}，${inside ? '完整在视窗内 ✓' : '越界 ✗'}`;
          qs('cornerStatus').dataset.state = inside ? 'pass' : 'fail';
        }
      },
    });

    state.lastRun = { total, translations: state.translations, transformWrites: state.transformWrites, records };
    setStatus(`完成：${total} 次平移 · 底片重建 ${library.buildCount} 次（预算 ≤2）`, 'done');
    qs('currentPhase').textContent = total === CANONICAL_TOTAL
      ? '24 次记录完成：31×17 →（中点）→ 36×15'
      : `${total} 次扩展记录完成：尺寸与边角已核验`;
    logEvent('info', `巡看完成：${total} 次平移全部仅写入 transform；会话内底片构建总数 ${library.buildCount}`);
    refreshCalibrationReadout();
    renderExportPreview();
    return state.lastRun;
  } catch (err) {
    setStatus(`执行异常：${err.message}`, 'fail');
    logEvent('error', String(err && err.stack || err));
    throw err;
  } finally {
    state.running = false;
  }
}

function resetView() {
  if (state.running) return;
  motion.style.transform = 'translate3d(0px, 0px, 0px)';
  applyStageGeometry(state.total);
  showSize(PLATE_SIZES.initial, { reason: '重置视图（复用缓存表面，不重建）' });
  qs('currentX').textContent = '0.00px';
  qs('currentPhase').textContent = '已重置到初始 31×17';
  qs('cornerStatus').textContent = '—';
  setStatus('已重置（缓存表面复用，重建计数不变）', 'idle');
}

/* ---------------- 导出与核验表 ---------------- */

function renderExportPreview() {
  const size = state.activeSize;
  const { canvas, layout } = renderExportCanvas(size.width, size.height, state.scale);
  canvas.className = 'export-canvas';
  canvas.dataset.export = `${size.width}x${size.height}@${state.scale}`;
  const box = qs('exportPreviewBox');
  box.innerHTML = '';
  box.appendChild(canvas);
  qs('exportDimCurrent').textContent =
    `${size.width}×${size.height} × ${state.scale} → 物理画布 ${layout.W}×${layout.H} px；校准块物理矩形 (${layout.x},${layout.y}) ${layout.w}×${layout.h}`;
  qs('exportCalText').textContent =
    `导出校准块 ${layout.w}×${layout.h} 物理像素，逐像素 #FF00FF 核验见下表`;
  const dl = qs('btnExport');
  dl.dataset.exportName = `film-negative_${size.width}x${size.height}_scale${state.scale}.png`;
}

function verifyAllExports() {
  const tbody = qs('exportTableBody');
  tbody.innerHTML = '';
  const rows = [];
  for (const size of [PLATE_SIZES.initial, PLATE_SIZES.resized]) {
    for (const scale of EXPORT_SCALES) {
      const { canvas, layout } = renderExportCanvas(size.width, size.height, scale);
      const pixel = assertCalibrationRectPixels(canvas, layout);
      rows.push({ size, scale, layout, pixel });
      const tr = document.createElement('tr');
      tr.className = pixel.ok ? 'row-ok' : 'row-bad';
      tr.innerHTML = `
        <td>${size.width}×${size.height}</td>
        <td>${scale}</td>
        <td>${layout.W}×${layout.H}</td>
        <td>(${layout.x},${layout.y}) ${layout.w}×${layout.h}</td>
        <td>${pixel.ok ? `✓ ${pixel.checked} 像素全等` : `✗ ${JSON.stringify(pixel.firstBad)}`}</td>`;
      tbody.appendChild(tr);
    }
  }
  renderExportPreview();
  return rows;
}

function exportPng() {
  const boxCanvas = qs('exportPreviewBox').querySelector('canvas');
  if (!boxCanvas) return;
  boxCanvas.toBlob((blob) => {
    if (!blob) { logEvent('error', 'PNG 导出失败：toBlob 返回空'); return; }
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = qs('btnExport').dataset.exportName || 'film-negative.png';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 4000);
    logEvent('info', `已导出 ${a.download}（${boxCanvas.width}×${boxCanvas.height} 物理像素，本地下载）`);
  }, 'image/png');
}

function setScale(scale) {
  state.scale = scale;
  document.querySelectorAll('[data-scale]').forEach((btn) => {
    btn.dataset.active = String(Number(btn.dataset.scale) === scale);
    btn.setAttribute('aria-pressed', String(Number(btn.dataset.scale) === scale));
  });
  verifyAllExports();
}

function setZoom(zoom) {
  state.zoom = zoom;
  stage.style.zoom = String(zoom);
  document.querySelectorAll('[data-zoom]').forEach((btn) => {
    btn.dataset.active = String(Number(btn.dataset.zoom) === zoom);
  });
}

/* ---------------- 控件绑定与启动 ---------------- */

function bindControls() {
  qs('btnRun24').addEventListener('click', () => runScenario({ total: CANONICAL_TOTAL }));
  qs('btnRun37').addEventListener('click', () => runScenario({ total: EXTENDED_TOTAL }));
  qs('btnReplay').addEventListener('click', () => runScenario({ total: state.total }));
  qs('btnReset').addEventListener('click', resetView);
  qs('btnExport').addEventListener('click', exportPng);
  qs('btnVerify').addEventListener('click', async () => {
    qs('selftestReport').scrollIntoView({ behavior: 'smooth', block: 'start' });
    const result = await runBrowserSelfTests(api);
    if (!result.ok) logEvent('error', `浏览器核验存在失败项：${result.failed}/${result.total}`);
  });
  qs('btnRunCustom').addEventListener('click', () => {
    const n = Number(qs('customTotal').value);
    if (!Number.isInteger(n) || n < 2 || n > 500) {
      setStatus('自定义次数需为 2–500 的整数', 'fail');
      return;
    }
    runScenario({ total: n });
  });
  document.querySelectorAll('[data-scale]').forEach((btn) => {
    btn.addEventListener('click', () => setScale(Number(btn.dataset.scale)));
  });
  document.querySelectorAll('[data-zoom]').forEach((btn) => {
    btn.addEventListener('click', () => setZoom(Number(btn.dataset.zoom)));
  });
  qs('speedSelect').addEventListener('change', (e) => {
    state.speedMs = Number(e.target.value);
  });
}

// 早期错误收集（index.html 内联脚本已初始化 window.__pageErrors）
window.addEventListener('error', (e) => {
  (window.__pageErrors ||= []).push({ message: e.message, source: e.filename, line: e.lineno });
});
window.addEventListener('unhandledrejection', (e) => {
  (window.__pageErrors ||= []).push({ message: `unhandledrejection: ${e.reason && e.reason.message || e.reason}` });
});

const api = {
  core,
  library,
  paintStats,
  state,
  runScenario,
  resetView,
  setScale,
  setZoom,
  verifyAllExports,
  renderExportPreview,
  runSelfTests: () => runBrowserSelfTests(api),
  getDiagnostics: () => ({
    buildCount: library.buildCount,
    builds: library.builds.map((b) => ({ ...b })),
    platePaintCalls: paintStats.platePaintCalls,
    exportPaintCalls: paintStats.exportPaintCalls,
    translations: state.translations,
    transformWrites: state.transformWrites,
    lastRun: state.lastRun ? { total: state.lastRun.total, translations: state.lastRun.translations } : null,
    pageErrors: window.__pageErrors || [],
  }),
};
window.FilmPreview = api;

function init() {
  bindControls();
  setZoom(state.zoom);
  setScale(state.scale); // 会渲染导出矩阵与预览
  applyStageGeometry(CANONICAL_TOTAL);
  showSize(PLATE_SIZES.initial, { reason: '页面初次出现' }); // 构建 #1
  updateBuildPanel();
  logEvent('info', '页面就绪：合成输入仅含 31×17 / 36×15 两种底片尺寸与四分之一像素水平位移');

  if (SELFTEST_MODE) {
    setStatus('自测模式：由 tests/selftest 驱动', 'running');
    runBrowserSelfTests(api).catch((err) => {
      document.documentElement.dataset.selftestStatus = 'fail';
      document.title = 'SELFTEST FATAL';
      const summary = qs('selftestSummary');
      if (summary) summary.textContent = `自测执行异常：${err.message}`;
      const json = document.createElement('script');
      json.id = 'selftest-result-json';
      json.type = 'application/json';
      json.textContent = JSON.stringify({ ok: false, fatal: String(err && err.stack || err) });
      document.head.appendChild(json);
    });
  } else {
    // 普通入口：初次出现后自动播放题面 canonical 24 次记录（约 2 秒）
    setTimeout(() => runScenario({ total: CANONICAL_TOTAL }), 350);
  }
}

init();
