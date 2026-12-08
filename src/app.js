// 浏览器入口逻辑：Canvas 渲染 + 指针命中 + 悬停编号/清空 + 数据集切换 + 核验面板。
// 纯前端、无外部依赖；核心计算全部来自 src/ 下的纯模块，测试页与本页共用。

import { DESIGN, buildDataset } from './datasets.js';
import { HitEngine } from './hitengine.js';
import { buildProbeRound } from './probes.js';
import { drawBoard } from './render.js';

const canvas = document.getElementById('board');
const ctx = canvas.getContext('2d');

const els = {
  badge: document.getElementById('hover-badge'),
  no: document.getElementById('hb-no'),
  meta: document.getElementById('hb-meta'),
  detailNo: document.getElementById('hd-no'),
  detailColumn: document.getElementById('hd-column'),
  detailLayer: document.getElementById('hd-layer'),
  detailCoords: document.getElementById('hd-coords'),
  detailChecks: document.getElementById('hd-checks'),
  selfcheck: document.getElementById('selfcheck'),
  selfcheckText: document.getElementById('selfcheck-text'),
  perfStatus: document.getElementById('pf-status'),
  perfAvg: document.getElementById('pf-avg'),
  perfExact: document.getElementById('pf-exact'),
  perfPoints: document.getElementById('pf-points'),
  perfMax: document.getElementById('pf-max'),
  perfBudget: document.getElementById('pf-budget'),
  perfNaive: document.getElementById('pf-naive'),
  perfMs: document.getElementById('pf-ms'),
  perfMeter: document.getElementById('pf-meter'),
  perfDetail: document.getElementById('pf-detail'),
  toggleLabels: document.getElementById('toggle-labels'),
  toggleProbes: document.getElementById('toggle-probes'),
  scenarioBanner: document.getElementById('scenario-banner'),
};

const state = {
  key: 'sample32',
  ds: null,
  engine: null,
  round: null,
  hoverZone: null,
  pointer: null,
  showLabels: true,
  showProbes: false,
  report: null,
  lastResult: null,
};

let readyResolve;
const ready = new Promise((resolve) => { readyResolve = resolve; });

/** 按 devicePixelRatio 设置后备缓冲，绘制仍使用 1800x900 设计坐标。 */
function setupBackingStore() {
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = Math.round(DESIGN.W * dpr);
  canvas.height = Math.round(DESIGN.H * dpr);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
}

function render() {
  drawBoard(ctx, state.ds, {
    hoverZoneId: state.hoverZone ? state.hoverZone.id : null,
    pointer: state.pointer,
    showLabels: state.showLabels,
    showProbes: state.showProbes,
    probes: state.round ? state.round.curated : [],
    colW: state.ds.columns[0]?.colW ?? 30,
  });
}

/** 客户端坐标 -> 设计坐标（兼容 CSS 缩放与响应式宽度）。 */
function toDesign(clientX, clientY) {
  const rect = canvas.getBoundingClientRect();
  return {
    x: ((clientX - rect.left) / rect.width) * DESIGN.W,
    y: ((clientY - rect.top) / rect.height) * DESIGN.H,
  };
}

function padNo(no) {
  return String(no).padStart(2, '0');
}

function setBadgeEmpty(reason) {
  els.badge.dataset.state = 'empty';
  els.no.textContent = '—';
  els.meta.textContent = reason || '移入画布查看热区编号';
  els.detailNo.textContent = '—';
  els.detailColumn.textContent = '—';
  els.detailLayer.textContent = '空白（无命中）';
  els.detailCoords.textContent = state.pointer ? `${state.pointer.x.toFixed(1)}, ${state.pointer.y.toFixed(1)}` : '—';
  els.detailChecks.textContent = '0';
}

function applyHover(p) {
  state.pointer = p;
  const result = state.engine.hitTest(p);
  state.lastResult = result;
  const zone = result.zone;
  state.hoverZone = zone;

  if (!zone) {
    els.badge.dataset.state = 'empty';
    els.no.textContent = '—';
    els.meta.textContent = '空白区域：未命中任何热区，悬停编号已清空';
    els.detailNo.textContent = '—';
    els.detailColumn.textContent = '—';
    els.detailLayer.textContent = '空白';
    els.detailChecks.textContent = String(result.exactChecks);
  } else {
    els.badge.dataset.state = 'hit';
    els.no.textContent = `#${padNo(zone.no)}`;
    els.meta.textContent = `第 ${zone.column} 栏 · ${zone.layerLabel}（叠放${zone.layer === 'upper' ? '顶层' : '下层'}）`;
    els.detailNo.textContent = `#${padNo(zone.no)}`;
    els.detailColumn.textContent = `第 ${zone.column} 栏`;
    els.detailLayer.textContent = zone.layerLabel;
    els.detailChecks.textContent = `${result.exactChecks} 次（本点）`;
  }
  els.detailCoords.textContent = `${p.x.toFixed(1)}, ${p.y.toFixed(1)}`;
  render();
  return result;
}

function clearHover(reason) {
  state.hoverZone = null;
  state.pointer = null;
  state.lastResult = null;
  setBadgeEmpty(reason);
  render();
}

function loadDataset(key) {
  state.key = key;
  state.ds = buildDataset(key);
  state.engine = new HitEngine(state.ds);
  state.round = buildProbeRound(state.ds);
  state.hoverZone = null;
  state.pointer = null;
  state.lastResult = null;

  document.querySelectorAll('.ds-btn').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.dataset === key);
    btn.setAttribute('aria-pressed', btn.dataset.dataset === key ? 'true' : 'false');
  });
  setBadgeEmpty('移入画布查看热区编号');
  renderPerf();
  render();
}

function renderPerf() {
  const d = state.report ? state.report.datasets[state.key] : null;
  if (!d) {
    els.perfStatus.textContent = '整轮自检运行中…';
    els.perfStatus.className = 'pf-status pending';
    els.perfAvg.textContent = '—';
    els.perfExact.textContent = '—';
    els.perfPoints.textContent = '—';
    els.perfMax.textContent = '—';
    els.perfBudget.textContent = '—';
    els.perfNaive.textContent = '—';
    els.perfMs.textContent = '—';
    els.perfMeter.style.width = '0%';
    els.perfDetail.textContent = '正在运行 32 栏 / 45 栏完整边界与性能核验…';
    return;
  }
  const pass = d.avgPerPoint <= 2 && d.maxPerPoint <= 2;
  els.perfStatus.textContent = pass ? '预算达标 ✓' : '超出预算 ✗';
  els.perfStatus.className = `pf-status ${pass ? 'ok' : 'bad'}`;
  els.perfAvg.textContent = `${d.avgPerPoint.toFixed(4)} 次/点`;
  els.perfExact.textContent = `${d.exactChecks} 次`;
  els.perfPoints.textContent = `${d.pointCount} 点`;
  els.perfMax.textContent = `${d.maxPerPoint} 次（峰值）`;
  els.perfBudget.textContent = `2N = ${2 * d.pointCount} 次`;
  els.perfNaive.textContent = `朴素全量 ${d.naiveFullScanChecks} 次（${d.naiveAvgPerPoint}/点）`;
  els.perfMs.textContent = `整轮 ${d.roundMs} ms · 加压 12000 点 ${d.stress.ms} ms`;
  els.perfMeter.style.width = `${Math.min(100, (d.avgPerPoint / 2) * 100)}%`;
  els.perfMeter.dataset.over = d.avgPerPoint > 2 ? '1' : '0';
  els.perfDetail.textContent =
    `包围盒粗筛 ${d.bboxChecks} 次、拒绝 ${d.bboxRejects} 次；` +
    `优化后较朴素全量扫描减少 ${d.savedVsNaive} 次精确轮廓比较。`;
}

async function runSelfCheck() {
  els.selfcheckText.textContent = '自检运行中…';
  try {
    const suite = await import('../tests/suite.js');
    const report = suite.runSuite();
    state.report = report;
    document.documentElement.dataset.suite = report.ok ? 'pass' : 'fail';
    els.selfcheck.dataset.state = report.ok ? 'ok' : 'bad';
    els.selfcheckText.textContent = report.ok
      ? `自检通过 ${report.passed}/${report.total} 项 · 两轮 ≤2 次/点`
      : `自检失败 ${report.failed}/${report.total} 项（打开测试页查看）`;
    renderPerf();
    return report;
  } catch (err) {
    document.documentElement.dataset.suite = 'error';
    els.selfcheck.dataset.state = 'bad';
    els.selfcheckText.textContent = '自检模块加载失败（请通过本地 HTTP 打开）';
    console.error('[board selfcheck]', err);
    return null;
  }
}

// ---- 事件绑定 ----
canvas.addEventListener('pointermove', (e) => {
  const p = toDesign(e.clientX, e.clientY);
  applyHover(p);
});
canvas.addEventListener('pointerdown', (e) => {
  const p = toDesign(e.clientX, e.clientY);
  applyHover(p);
});
canvas.addEventListener('pointerleave', () => clearHover('指针移出画布：空白，编号已清空'));
canvas.addEventListener('pointercancel', () => clearHover('指针事件取消：编号已清空'));

document.querySelectorAll('.ds-btn').forEach((btn) => {
  btn.addEventListener('click', () => loadDataset(btn.dataset.dataset));
});
els.toggleLabels.addEventListener('change', () => {
  state.showLabels = els.toggleLabels.checked;
  render();
});
els.toggleProbes.addEventListener('change', () => {
  state.showProbes = els.toggleProbes.checked;
  render();
});
document.getElementById('rerun-btn').addEventListener('click', () => {
  runSelfCheck();
});

window.addEventListener('resize', () => {
  // 仅 CSS 缩放，设计坐标映射自动适配；无需重建后备缓冲
  render();
});

// ---- 测试 / 截图场景钩子（?scenario=gap32|gap45|blank32）----
function runScenario() {
  const scenario = new URLSearchParams(window.location.search).get('scenario');
  if (!scenario) return null;
  let key = 'sample32';
  let pointId;
  let banner = '';
  if (scenario === 'gap32') {
    key = 'sample32'; pointId = 'c01-anchor-gap-center'; banner = '场景：32 栏 · 第 1 栏缺口中心 → 应悬停下层 #01';
  } else if (scenario === 'gap45') {
    key = 'wide45'; pointId = 'c01-anchor-gap-center'; banner = '场景：45 栏 · 缺口移位后第 1 栏缺口中心 → 应悬停下层 #01';
  } else if (scenario === 'blank32') {
    key = 'sample32'; pointId = 'gutter-1-upper-band'; banner = '场景：32 栏 · 栏间沟槽空白 → 编号应清空';
  } else {
    return null;
  }
  loadDataset(key);
  const pt = state.round.curated.find((q) => q.id === pointId);
  if (!pt) throw new Error(`场景探针缺失: ${pointId}`);
  const result = applyHover({ ...pt.p });
  els.scenarioBanner.textContent = banner;
  els.scenarioBanner.hidden = false;
  document.body.dataset.scenario = scenario;
  window.__boardScenario = {
    scenario,
    pointId,
    x: pt.p.x,
    y: pt.p.y,
    hoverNo: result.zone ? result.zone.no : null,
    hoverId: result.zone ? result.zone.id : null,
    exactChecks: result.exactChecks,
  };
  return window.__boardScenario;
}

// ---- 对外调试 / 浏览器集成测试 API ----
window.__board = {
  ready,
  // 启动后由 runSelfCheck() 赋值为 Promise，外部驱动可 await 整页自检完成
  suiteReady: null,
  api: {
    state,
    loadDataset,
    applyHover,
    clearHover,
    toDesign,
    hoverAtDesign(x, y) { return applyHover({ x, y }); },
    hoverAtClient(clientX, clientY) { return applyHover(toDesign(clientX, clientY)); },
    getReport: () => state.report,
    getScenario: () => window.__boardScenario || null,
  },
};

// ---- 启动 ----
setupBackingStore();
loadDataset('sample32');
const scenarioResult = runScenario();
readyResolve();
window.__board.suiteReady = runSelfCheck();

// 场景结果同时写到 document 属性，便于 headless --dump-dom / CDP 核验
if (scenarioResult) {
  document.body.dataset.scenarioHoverNo = String(scenarioResult.hoverNo ?? '');
  document.body.dataset.scenarioHoverId = scenarioResult.hoverId || '';
  const marker = document.createElement('div');
  marker.id = 'scenario-result';
  marker.dataset.hoverNo = String(scenarioResult.hoverNo ?? '');
  marker.dataset.hoverId = scenarioResult.hoverId || '';
  marker.textContent = JSON.stringify(scenarioResult);
  document.body.appendChild(marker);
}
