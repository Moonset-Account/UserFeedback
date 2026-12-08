/**
 * index.html 交互控制器：合成数据 -> 双画布渲染（修复版 + 旧对照）->
 * 调用计数间谍 + 像素审计 -> 实时指标面板。所有状态变化后重绘并重新核验。
 */
import {
  VIEW_WIDTH,
  VIEW_HEIGHT,
  MAX_DRAW_CALLS,
  COLORS,
  valueToRow,
  renderWaveform,
  renderPerSample,
  auditPaintedPixels,
  createCallSpy,
  readPixelRGBA,
  hexToRgb,
} from './waveform.js';
import { makeSyntheticBuffer } from './scenarios.js';
import { runAcceptanceChecks } from './acceptance.js';

const $ = (id) => document.getElementById(id);

/** 脉冲移动预设（offset 会在切换 N 时夹紧到 N-1，保证始终合法）。 */
const PULSE_PRESETS = [
  { reverseColumn: 37, reverseOffset: 5, label: '初始位：绝对第 37 列 · 列内偏移 5' },
  { reverseColumn: 52, reverseOffset: 16, label: '移动 ①：绝对第 52 列 · 列内偏移 16' },
  { reverseColumn: 70, reverseOffset: 31, label: '移动 ②：绝对第 70 列 · 列末附近偏移 31' },
  { reverseColumn: 12, reverseOffset: 0, label: '移动 ③：绝对第 12 列 · 列首边界偏移 0' },
];

const TOTAL_COLUMNS = 128; // 合成缓冲总列数（滚动窗口 96 列，可滚 32 列）

const params = new URLSearchParams(location.search);
const queryPpc = Number(params.get('ppc'));
const state = {
  ppc: [32, 45, 64].includes(queryPpc) ? queryPpc : 32,
  presetIndex: Math.min(PULSE_PRESETS.length - 1, Math.max(0, Number(params.get('pulse')) || 0)),
  pulseWidth: [1, 2, 3].includes(Number(params.get('width'))) ? Number(params.get('width')) : 1,
  scrollColumns: Math.min(32, Math.max(0, Number(params.get('scroll')) || 0)),
  zoom: params.get('zoom') === '1' || params.get('zoom') === '3',
  auto: false,
};

/* 画布与 spy（安装一次，每次渲染 reset 计数） */
const mainCanvas = $('canvas-main');
const baseCanvas = $('canvas-baseline');
const mainCtx = mainCanvas.getContext('2d', { willReadFrequently: true });
const baseCtx = baseCanvas.getContext('2d', { willReadFrequently: true });
const mainSpy = createCallSpy(mainCtx);
const baseSpy = createCallSpy(baseCtx);

/* 96 个列审计格 */
const auditStrip = $('audit-strip');
const auditCells = [];
for (let x = 0; x < VIEW_WIDTH; x += 1) {
  const cell = document.createElement('i');
  cell.dataset.x = String(x);
  auditStrip.appendChild(cell);
  auditCells.push(cell);
}

let autoTimer = null;

function effectivePreset() {
  const p = PULSE_PRESETS[state.presetIndex];
  return { ...p, reverseOffset: Math.min(p.reverseOffset, state.ppc - 1) };
}

function buildModel() {
  const preset = effectivePreset();
  const buf = makeSyntheticBuffer({
    samplesPerColumn: state.ppc,
    totalColumns: TOTAL_COLUMNS,
    peakColumn: 10,
    peakOffset: Math.min(16, state.ppc - 1),
    reverseColumn: preset.reverseColumn,
    reverseOffset: preset.reverseOffset,
    reverseWidth: state.pulseWidth,
  });
  const windowStart = state.scrollColumns * state.ppc;
  const model = {
    name: 'interactive',
    samples: buf.samples,
    samplesPerColumn: state.ppc,
    windowStart,
    domain: [-1, 1],
    baseline: 0,
  };
  return { model, meta: buf.meta, preset };
}

function checkPulseVisibility(mainAudit, meta, model) {
  const rel = meta.reverseIndex - model.windowStart;
  const inWindow = rel >= 0 && rel < VIEW_WIDTH * model.samplesPerColumn;
  const chip = $('chip-pulse');
  const num = $('num-pulse');
  if (!inWindow) {
    chip.className = 'chip warn';
    num.textContent = '已滚出窗口';
    return;
  }
  const viewCol = Math.floor(rel / model.samplesPerColumn);
  const bottomRow = valueToRow(meta.reverseAmplitude, model.domain, VIEW_HEIGHT);
  const col = mainAudit.perColumn[viewCol];
  const px = readPixelRGBA(mainCtx, viewCol, bottomRow);
  const [r, g, b] = hexToRgb(COLORS.reverse);
  const colorOk = px[0] === r && px[1] === g && px[2] === b && px[3] === 255;
  const rowOk = col.actualBottom === bottomRow;
  if (colorOk && rowOk) {
    chip.className = 'chip ok';
    num.textContent = `第 ${viewCol} 列底行 ${bottomRow} 反向色 ✓`;
  } else {
    chip.className = 'chip bad';
    num.textContent = `第 ${viewCol} 列核验异常`;
  }
}

function render() {
  const { model, meta, preset } = buildModel();

  /* 修复后渲染 */
  mainSpy.reset();
  mainCtx.clearRect(0, 0, mainCanvas.width, mainCanvas.height);
  const mainResult = renderWaveform(mainCtx, model);
  const mainAudit = auditPaintedPixels(mainCanvas, model);
  const mainCalls = mainSpy.paintCalls();

  $('num-main-calls').textContent = String(mainCalls);
  $('chip-main-calls').className = 'chip ' + (mainCalls <= MAX_DRAW_CALLS ? 'ok' : 'bad');
  $('chip-main-calls').title = `渲染器自计 ${mainResult.drawCalls}；spy 统计 fillRect=${mainSpy.counts.fillRect ?? 0}`;

  const auditNum = $('num-audit');
  if (mainAudit.ok) {
    $('chip-audit').className = 'chip ok';
    auditNum.textContent = '96/96 列一致 ✓';
  } else {
    $('chip-audit').className = 'chip bad';
    auditNum.textContent = `${mainAudit.mismatches.length} 列不一致 ✗`;
  }

  for (let x = 0; x < VIEW_WIDTH; x += 1) {
    const c = mainAudit.perColumn[x];
    const cell = auditCells[x];
    cell.classList.toggle('bad', !c.ok);
    cell.title = c.empty
      ? `列 ${x}：空列（无采样）`
      : `列 ${x}：期望 top=${c.expectedTop}/bottom=${c.expectedBottom}，实际 top=${c.actualTop}/bottom=${c.actualBottom}`;
  }

  checkPulseVisibility(mainAudit, meta, model);

  /* 旧对照渲染 */
  baseSpy.reset();
  baseCtx.clearRect(0, 0, baseCanvas.width, baseCanvas.height);
  renderPerSample(baseCtx, model);
  const baseAudit = auditPaintedPixels(baseCanvas, model);
  const baseCalls = baseSpy.paintCalls();
  $('num-base-calls').textContent = String(baseCalls);
  $('num-base-ppc').textContent = String(state.ppc);
  $('chip-base-calls').className = 'chip bad';
  const baseAuditNum = $('num-base-audit');
  if (baseAudit.ok) {
    $('chip-base-audit').className = 'chip ok';
    baseAuditNum.textContent = '位置正确 ✓';
  } else {
    $('chip-base-audit').className = 'chip bad';
    baseAuditNum.textContent = `${baseAudit.mismatches.length} 列不一致`;
  }

  /* 状态读数 */
  $('pulse-readout').textContent =
    `${preset.label}；脉冲绝对下标=${meta.reverseIndex}，宽度=${state.pulseWidth} 采样，振幅=${meta.reverseAmplitude}`;
  const windowEndCol = state.scrollColumns + VIEW_WIDTH;
  $('scroll-readout').textContent =
    `windowStart=${model.windowStart} 样本；视口覆盖绝对列 [${state.scrollColumns}, ${windowEndCol})（共 ${VIEW_WIDTH} 列 × ${state.ppc} 点 = ${VIEW_WIDTH * state.ppc} 样本）`;
  $('range-scroll').value = String(state.scrollColumns);
}

/* ------------------------------- 控件绑定 ------------------------------- */

document.querySelectorAll('#seg-ppc button').forEach((btn) => {
  btn.addEventListener('click', () => {
    state.ppc = Number(btn.dataset.ppc);
    document.querySelectorAll('#seg-ppc button').forEach((b) => {
      b.setAttribute('aria-pressed', String(b === btn));
    });
    render();
  });
});

$('btn-move-pulse').addEventListener('click', () => {
  state.presetIndex = (state.presetIndex + 1) % PULSE_PRESETS.length;
  render();
});

$('sel-pulse-width').addEventListener('change', (e) => {
  state.pulseWidth = Number(e.target.value);
  render();
});

const scrollRange = $('range-scroll');
scrollRange.addEventListener('input', () => {
  state.scrollColumns = Number(scrollRange.value);
  render();
});

$('btn-scroll-left').addEventListener('click', () => {
  state.scrollColumns = Math.max(0, state.scrollColumns - 1);
  render();
});
$('btn-scroll-right').addEventListener('click', () => {
  state.scrollColumns = Math.min(32, state.scrollColumns + 1);
  render();
});

$('chk-auto').addEventListener('change', (e) => {
  state.auto = e.target.checked;
  if (autoTimer) { clearInterval(autoTimer); autoTimer = null; }
  if (state.auto) {
    let dir = 1;
    autoTimer = setInterval(() => {
      let next = state.scrollColumns + dir;
      if (next >= 32) { next = 32; dir = -1; }
      if (next <= 0) { next = 0; dir = 1; }
      state.scrollColumns = next;
      render();
    }, 900);
  }
});

$('chk-zoom').checked = state.zoom;
$('shell-main').classList.toggle('zoom', state.zoom);
$('shell-baseline').classList.toggle('zoom', state.zoom);
$('chk-zoom').addEventListener('change', (e) => {
  state.zoom = e.target.checked;
  $('shell-main').classList.toggle('zoom', state.zoom);
  $('shell-baseline').classList.toggle('zoom', state.zoom);
});

$('btn-open-tests').addEventListener('click', () => {
  location.href = 'tests/browser-tests.html';
});

/* 页面内运行完整验收套件（真实 DOM canvas 后端） */
$('btn-run-accept').addEventListener('click', () => {
  const btn = $('btn-run-accept');
  const reportEl = $('accept-report');
  btn.disabled = true;
  btn.innerHTML = '<span class="spinner"></span> 正在运行…';
  // 让 spinner 先绘制一帧
  setTimeout(() => {
    try {
      const report = runAcceptanceChecks({
        createCanvas(width, height) {
          const c = document.createElement('canvas');
          c.width = width; c.height = height;
          return c;
        },
      });
      const summary = document.createElement('p');
      summary.className = 'readout';
      summary.style.margin = '0 0 8px';
      summary.innerHTML = report.ok
        ? `<b style="color:var(--ok)">全部通过 ${report.passed}/${report.total}</b>（含 3072/4320 调用复现、≤192 上限、96 列像素核验、滚动与边界）`
        : `<b style="color:var(--bad)">失败 ${report.failed}/${report.total}</b>`;
      const list = document.createElement('div');
      for (const r of report.results) {
        const item = document.createElement('div');
        item.className = `acc-item ${r.ok ? 'pass' : 'fail'}`;
        const id = document.createElement('span'); id.className = 'acc-id'; id.textContent = r.id;
        const st = document.createElement('span'); st.className = 'acc-status'; st.textContent = r.ok ? 'PASS' : 'FAIL';
        const nm = document.createElement('span'); nm.textContent = r.name;
        const dt = document.createElement('span'); dt.className = 'acc-detail'; dt.textContent = r.detail || '';
        item.append(id, st, nm, dt);
        list.appendChild(item);
      }
      reportEl.replaceChildren(summary, list);
    } catch (err) {
      reportEl.textContent = '验收运行异常：' + (err && err.stack ? err.stack : String(err));
    } finally {
      btn.disabled = false;
      btn.textContent = '▶ 重新运行全部验收检查';
    }
  }, 30);
});

/* 初始同步分段按钮状态 */
document.querySelectorAll('#seg-ppc button').forEach((b) => {
  b.setAttribute('aria-pressed', String(Number(b.dataset.ppc) === state.ppc));
});

render();
