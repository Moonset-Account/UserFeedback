// src/app.js — 浏览器交互入口的 DOM 接线（核心逻辑全部在 src/core.js）
import {
  CANVAS_WIDTH,
  CANVAS_HEIGHT,
  ARCHIVE_LIMIT_BYTES,
  SignoffHistory,
  createBaseLayer,
  renderStamps,
  diffBuffers,
  rectFromHex,
  makeThirtyTwoStamps,
  makeFortyFiveOverlapStamps,
  overlapStats,
  naiveSnapshotArchiveBytes,
  nowMs,
  BRANCH_STAMP,
  LAST_STAMP_32,
} from './core.js';
import { runChecks, referenceRenderOpaque } from '../tests/checks.js';

const $ = (id) => document.getElementById(id);

const stage = $('stage');
const overlay = $('overlay');
const wrap = $('stage-wrap');
const stageCtx = stage.getContext('2d', { willReadFrequently: true });
const overlayCtx = overlay.getContext('2d');

const probeEl = $('probe');
const logEl = $('log');
const chipEl = $('canvas-state-chip');
const stampCountEl = $('stat-stamps');
const redoCountEl = $('stat-redo');
const renderMsEl = $('stat-render');
const archiveSizeEl = $('stat-archive');
const archiveBarEl = $('archive-bar');
const archivePctEl = $('stat-archive-pct');
const archiveChipEl = $('archive-chip');
const selfSummaryEl = $('selfcheck-summary');
const selfListEl = $('selfcheck-list');

const btnFlow = $('btn-flow');
const btnLoad32 = $('btn-load32');
const btnLoad45 = $('btn-load45');
const btnUndo = $('btn-undo');
const btnRedo = $('btn-redo');
const btnReset = $('btn-reset');
const btnExport = $('btn-export');
const btnSelfCheck = $('btn-selfcheck');
const btnClearLog = $('btn-clear-log');
const swatchesEl = $('swatches');
const colorPicker = $('color-picker');

// 固定合成底层笔迹（与测试同一构造函数、同一固定种子）
const base = createBaseLayer(CANVAS_WIDTH, CANVAS_HEIGHT);
const doc = new SignoffHistory(CANVAS_WIDTH, CANVAS_HEIGHT, base);

let lastBuffer = null;
let lastRenderMs = 0;
let currentColor = '#E63946';
let drag = null;
let flowBusy = false;

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// ---------------------------------------------------------------------------
// 日志与状态
// ---------------------------------------------------------------------------

function log(message, kind = '') {
  const li = document.createElement('li');
  if (kind) li.className = kind;
  const time = new Date();
  const hh = String(time.getHours()).padStart(2, '0');
  const mm = String(time.getMinutes()).padStart(2, '0');
  const ss = String(time.getSeconds()).padStart(2, '0');
  const t = document.createElement('span');
  t.className = 't';
  t.textContent = `${hh}:${mm}:${ss}`;
  const body = document.createElement('span');
  body.textContent = message;
  li.append(t, body);
  logEl.appendChild(li);
  while (logEl.children.length > 80) logEl.removeChild(logEl.firstChild);
  logEl.scrollTop = logEl.scrollHeight;
}

function setChip(text, kind = '') {
  chipEl.textContent = text;
  chipEl.className = 'chip' + (kind ? ` ${kind}` : '');
}

function updateStats() {
  stampCountEl.textContent = `${doc.stamps.length} 笔`;
  redoCountEl.textContent = `${doc.redoStack.length} 笔`;
  renderMsEl.textContent = `${lastRenderMs.toFixed(2)} ms`;

  const bytes = doc.archiveBytes();
  const limit = ARCHIVE_LIMIT_BYTES;
  archiveSizeEl.textContent = `${bytes.toLocaleString('en-US')} B / ${limit.toLocaleString('en-US')} B`;
  const pct = (100 * bytes) / limit;
  archiveBarEl.style.width = `${Math.min(100, pct).toFixed(2)}%`;
  archiveBarEl.classList.toggle('over', bytes > limit);
  archivePctEl.textContent = `占用上限 ${pct.toFixed(2)}%（上限 24 KiB，RSG1 命令存档）`;
  const ok = bytes <= limit;
  archiveChipEl.textContent = ok ? '存档达标' : '存档超限';
  archiveChipEl.className = 'chip ' + (ok ? 'ok' : 'bad');

  btnUndo.disabled = !doc.canUndo || flowBusy;
  btnRedo.disabled = !doc.canRedo || flowBusy;
}

function render() {
  const t0 = nowMs();
  const buf = doc.render();
  lastBuffer = buf;
  const image = stageCtx.createImageData(CANVAS_WIDTH, CANVAS_HEIGHT);
  image.data.set(buf);
  stageCtx.putImageData(image, 0, 0);
  lastRenderMs = nowMs() - t0;
  updateStats();
}

// ---------------------------------------------------------------------------
// 指针手绘矩形落印
// ---------------------------------------------------------------------------

function eventCell(event) {
  const rect = stage.getBoundingClientRect();
  const fx = ((event.clientX - rect.left) / rect.width) * CANVAS_WIDTH;
  const fy = ((event.clientY - rect.top) / rect.height) * CANVAS_HEIGHT;
  return {
    x: Math.max(0, Math.min(CANVAS_WIDTH - 1, Math.floor(fx))),
    y: Math.max(0, Math.min(CANVAS_HEIGHT - 1, Math.floor(fy))),
  };
}

function updateProbe(cell) {
  if (!lastBuffer || !cell) {
    probeEl.textContent = '坐标 —   RGBA —';
    return;
  }
  const i = (cell.y * CANVAS_WIDTH + cell.x) * 4;
  probeEl.textContent = `(${cell.x},${cell.y}) rgba(${lastBuffer[i]},${lastBuffer[i + 1]},${lastBuffer[i + 2]},${lastBuffer[i + 3]})`;
}

function drawOverlayPreview() {
  overlayCtx.clearRect(0, 0, CANVAS_WIDTH, CANVAS_HEIGHT);
  if (!drag) return;
  const x = Math.min(drag.sx, drag.cx);
  const y = Math.min(drag.sy, drag.cy);
  const w = Math.abs(drag.cx - drag.sx) + 1;
  const h = Math.abs(drag.cy - drag.sy) + 1;
  overlayCtx.globalAlpha = 0.38;
  overlayCtx.fillStyle = currentColor;
  overlayCtx.fillRect(x, y, w, h);
  overlayCtx.globalAlpha = 1;
  overlayCtx.lineWidth = 1;
  overlayCtx.strokeStyle = currentColor;
  overlayCtx.strokeRect(x + 0.5, y + 0.5, Math.max(0, w - 1), Math.max(0, h - 1));
}

stage.addEventListener('pointerdown', (event) => {
  if (event.pointerType === 'mouse' && event.button !== 0) return;
  try { stage.setPointerCapture(event.pointerId); } catch { /* 某些环境不支持时忽略 */ }
  const cell = eventCell(event);
  drag = { sx: cell.x, sy: cell.y, cx: cell.x, cy: cell.y, moved: false };
  wrap.classList.add('dragging');
  drawOverlayPreview();
});

stage.addEventListener('pointermove', (event) => {
  const cell = eventCell(event);
  updateProbe(cell);
  if (!drag) return;
  drag.cx = cell.x;
  drag.cy = cell.y;
  if (Math.abs(cell.x - drag.sx) + Math.abs(cell.y - drag.sy) > 0) drag.moved = true;
  drawOverlayPreview();
});

function finishDrag() {
  if (!drag) return;
  const d = drag;
  drag = null;
  wrap.classList.remove('dragging');
  overlayCtx.clearRect(0, 0, CANVAS_WIDTH, CANVAS_HEIGHT);
  let x;
  let y;
  let w;
  let h;
  if (!d.moved) {
    x = d.sx; y = d.sy; w = 1; h = 1; // 单击 = 1×1 边界落印
  } else {
    x = Math.min(d.sx, d.cx);
    y = Math.min(d.sy, d.cy);
    w = Math.abs(d.cx - d.sx) + 1;
    h = Math.abs(d.cy - d.sy) + 1;
  }
  try {
    const command = doc.addStamp(rectFromHex(x, y, w, h, currentColor));
    render();
    setChip(`手动签批 · ${doc.stamps.length} 笔`);
    log(`手动落印 #${command.id}：矩形 (${x},${y}) ${w}×${h}，颜色 ${currentColor}（存档随之更新）`, 'ok');
  } catch (err) {
    log(`落印被拒绝：${err.message}`, 'bad');
  }
}

stage.addEventListener('pointerup', finishDrag);
stage.addEventListener('pointercancel', () => {
  drag = null;
  wrap.classList.remove('dragging');
  overlayCtx.clearRect(0, 0, CANVAS_WIDTH, CANVAS_HEIGHT);
});
stage.addEventListener('pointerleave', () => {
  if (!drag) updateProbe(null);
});

// ---------------------------------------------------------------------------
// 颜色选择
// ---------------------------------------------------------------------------

function markActiveSwatch(btn) {
  swatchesEl.querySelectorAll('.swatch').forEach((b) => b.classList.toggle('active', b === btn));
}
swatchesEl.querySelectorAll('.swatch').forEach((btn) => {
  btn.addEventListener('click', () => {
    currentColor = btn.dataset.color;
    colorPicker.value = currentColor;
    markActiveSwatch(btn);
  });
});
colorPicker.addEventListener('input', (event) => {
  currentColor = event.target.value;
  swatchesEl.querySelectorAll('.swatch').forEach((b) => b.classList.remove('active'));
});

// ---------------------------------------------------------------------------
// 场景与按钮
// ---------------------------------------------------------------------------

function verifyCurrentAgainst(stamps) {
  const expected = referenceRenderOpaque(base.data, stamps);
  const got = doc.render(); // 仅用于比对的全新缓冲（不影响屏幕）
  return diffBuffers(got, expected);
}

btnLoad32.addEventListener('click', () => {
  const stamps = makeThirtyTwoStamps();
  doc.loadStamps(stamps);
  render();
  setChip('32 笔签批层（末笔 #32 为固定红块）');
  const d = verifyCurrentAgainst(stamps);
  log(`载入题面主场景：32 笔不透明矩形（固定合成种子）。逐像素比对独立参考：失配 ${d.mismatchedPixels}/${d.totalPixels}。`,
    d.mismatchedPixels === 0 ? 'ok' : 'bad');
});

btnLoad45.addEventListener('click', () => {
  const stamps = makeFortyFiveOverlapStamps(45);
  doc.loadStamps(stamps);
  render();
  setChip('45 笔部分重叠压力场景');
  const stats = overlapStats(stamps);
  const d = verifyCurrentAgainst(stamps);
  const bytes = doc.archiveBytes();
  log(`载入 45 笔部分重叠场景：相交对 ${stats.intersectingPairs}（其中部分重叠 ${stats.partialPairs}）；像素失配 ${d.mismatchedPixels}；存档 ${bytes} B ≤ ${ARCHIVE_LIMIT_BYTES} B。`,
    d.mismatchedPixels === 0 && bytes <= ARCHIVE_LIMIT_BYTES ? 'ok' : 'bad');
});

function doUndo() {
  const popped = doc.undo();
  if (!popped) {
    log('当前没有可撤销的落印（已在底层笔迹）。', 'warn');
    return;
  }
  render();
  setChip(`已撤销 #${popped.id}（剩 ${doc.stamps.length} 笔）`);
  log(`撤销末笔 #${popped.id}：矩形 (${popped.x},${popped.y}) ${popped.w}×${popped.h} 已移除；画面由“底层笔迹 + 剩余 ${doc.stamps.length} 条命令”重放，下方笔迹重新露出。`, 'warn');
}

function doRedo() {
  const redone = doc.redo();
  if (!redone) {
    log('没有可重做的命令（若撤销后已新画，旧分支已被截断）。', 'warn');
    return;
  }
  render();
  setChip(`重做 #${redone.id}（当前 ${doc.stamps.length} 笔）`);
  log(`重做 #${redone.id}：该矩形落印按原参数重新盖印。`, '');
}

btnUndo.addEventListener('click', doUndo);
btnRedo.addEventListener('click', doRedo);

btnReset.addEventListener('click', () => {
  doc.reset();
  render();
  setChip('底层原有笔迹（合成基准）');
  log('已重置：清空全部签批命令，画布恢复为确定性合成的原有笔迹底层。', '');
});

btnExport.addEventListener('click', () => {
  const bytes = doc.toArchive();
  const blob = new Blob([bytes], { type: 'application/octet-stream' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `signoff-history-${doc.stamps.length}stamps.rsg`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
  log(`已导出 RSG1 独立存档 ${a.download}：${bytes.byteLength} B（上限 ${ARCHIVE_LIMIT_BYTES} B），可用 decodeArchive 解码复原。`, 'ok');
});

btnClearLog.addEventListener('click', () => { logEl.innerHTML = ''; });

// 键盘快捷键
window.addEventListener('keydown', (event) => {
  const target = event.target;
  if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT' || target.isContentEditable)) return;
  const mod = event.metaKey || event.ctrlKey;
  if (!mod) return;
  const key = event.key.toLowerCase();
  if (key === 'z') {
    event.preventDefault();
    if (event.shiftKey) doRedo(); else doUndo();
  } else if (key === 'y') {
    event.preventDefault();
    doRedo();
  }
});

// ---------------------------------------------------------------------------
// 一键题面流程演练（带分步停顿，便于肉眼观察）
// ---------------------------------------------------------------------------

btnFlow.addEventListener('click', async () => {
  if (flowBusy) return;
  flowBusy = true;
  btnFlow.disabled = true;
  updateStats();
  try {
    log('── 题面流程演练开始：全部使用固定合成输入 ──', '');

    // ① 32 笔连续叠画
    const stamps32 = makeThirtyTwoStamps();
    doc.loadStamps(stamps32);
    render();
    setChip('① 32 笔叠画完成');
    const state32 = lastBuffer;
    const ref32 = referenceRenderOpaque(base.data, stamps32);
    const d32 = diffBuffers(state32, ref32);
    log(`① 连续叠画 32 笔不透明色块：全 16384 像素与独立参考比对，失配 ${d32.mismatchedPixels}。`, d32.mismatchedPixels === 0 ? 'ok' : 'bad');
    await wait(320);

    // ② 撤销末笔
    const popped = doc.undo();
    render();
    setChip('② 已撤销第 32 笔，露出下方笔迹');
    const state31 = lastBuffer;
    const changed = diffBuffers(state32, state31);
    const ref31 = referenceRenderOpaque(base.data, stamps32.slice(0, 31));
    const d31 = diffBuffers(state31, ref31);
    const expectedChanged = LAST_STAMP_32.w * LAST_STAMP_32.h;
    const undoOk = changed.mismatchedPixels === expectedChanged && d31.mismatchedPixels === 0;
    log(`② 撤销末笔 #${popped.id}（固定矩形 ${LAST_STAMP_32.x},${LAST_STAMP_32.y} ${LAST_STAMP_32.w}×${LAST_STAMP_32.h}）：` +
      `撤销前后差异 ${changed.mismatchedPixels} 像素 = 末笔面积 ${expectedChanged}；` +
      `撤销后与“底层笔迹+前31笔”参考失配 ${d31.mismatchedPixels} —— 下方原有笔迹准确露出。`, undoOk ? 'ok' : 'bad');
    await wait(420);

    // ③ 再做一笔 → 旧分支不得重现
    doc.addStamp(BRANCH_STAMP);
    render();
    setChip('③ 撤销后新盖一笔：旧分支已截断');
    const branchState = lastBuffer;
    const refBranch = referenceRenderOpaque(base.data, [...stamps32.slice(0, 31), BRANCH_STAMP]);
    const db = diffBuffers(branchState, refBranch);
    const branchOk = doc.redoStack.length === 0 && doc.canRedo === false && db.mismatchedPixels === 0;
    const center = (() => {
      const i = (64 * CANVAS_WIDTH + 63) * 4;
      return [branchState[i], branchState[i + 1], branchState[i + 2]];
    })();
    const oldColorGone = !(center[0] === LAST_STAMP_32.r && center[1] === LAST_STAMP_32.g && center[2] === LAST_STAMP_32.b);
    log(`③ 随后再盖一笔（${BRANCH_STAMP.w}×${BRANCH_STAMP.h} 新矩形）：redo 栈=${doc.redoStack.length}、canRedo=${doc.canRedo}；` +
      `新画面与“前31笔+新笔”参考失配 ${db.mismatchedPixels}；旧末笔中心 (64,63) 颜色=${center.join(',')}，旧红块重现=${!oldColorGone}。`,
      branchOk && oldColorGone ? 'ok' : 'bad');
    await wait(320);

    // ④ 存档体积对照
    const bytes = doc.archiveBytes();
    const naive32 = naiveSnapshotArchiveBytes(32);
    const sizeOk = bytes <= ARCHIVE_LIMIT_BYTES;
    log(`④ 当前历史 ${doc.stamps.length} 条矩形命令的独立存档 = ${bytes} B（${(bytes / 1024).toFixed(2)} KiB），` +
      `上限 ${ARCHIVE_LIMIT_BYTES} B（24 KiB），占用 ${(100 * bytes / ARCHIVE_LIMIT_BYTES).toFixed(2)}%。` +
      `旧全帧快照方案 32 笔 = ${naive32.toLocaleString('en-US')} B = 2.00 MiB；命令存档压缩约 ${(naive32 / bytes).toFixed(0)}×。`,
      sizeOk ? 'ok' : 'bad');

    log(undoOk && branchOk && d32.mismatchedPixels === 0 && sizeOk
      ? '✅ 题面三项核心要求全部在本页核验通过：撤销露底、分支截断、存档 ≤24KiB。'
      : '❌ 演练中存在未通过项，请查看上方红色日志与自检面板。',
      undoOk && branchOk && d32.mismatchedPixels === 0 && sizeOk ? 'ok' : 'bad');
  } catch (err) {
    log(`演练异常：${err && err.message ? err.message : String(err)}`, 'bad');
  } finally {
    flowBusy = false;
    btnFlow.disabled = false;
    updateStats();
  }
});

// ---------------------------------------------------------------------------
// 页内自检（同一套 checks.js；额外加真实主画布 getImageData 回读）
// ---------------------------------------------------------------------------

function canvasReadbackCheck() {
  if (!lastBuffer) {
    return { category: '浏览器Canvas', name: '主画布 getImageData 回读与模型缓冲一致', ok: false, detail: '尚无渲染缓冲' };
  }
  const readback = stageCtx.getImageData(0, 0, CANVAS_WIDTH, CANVAS_HEIGHT).data;
  const d = diffBuffers(readback, lastBuffer, CANVAS_WIDTH, CANVAS_HEIGHT);
  return {
    category: '浏览器Canvas',
    name: '主画布 getImageData 回读与核心缓冲逐像素一致',
    ok: d.mismatchedPixels === 0,
    detail: `失配像素 ${d.mismatchedPixels}/${d.totalPixels}`,
  };
}

function renderSelfCheckResults(all) {
  selfListEl.innerHTML = '';
  const failed = all.filter((r) => !r.ok);
  for (const r of all) {
    const li = document.createElement('li');
    if (!r.ok) li.className = 'fail';
    const row = document.createElement('div');
    row.className = 'row';
    const badge = document.createElement('span');
    badge.className = `badge ${r.ok ? 'pass' : 'fail'}`;
    badge.textContent = r.ok ? 'PASS' : 'FAIL';
    const cat = document.createElement('span');
    cat.className = 'cat';
    cat.textContent = r.category;
    const name = document.createElement('span');
    name.textContent = r.name;
    row.append(badge, cat, name);
    const msg = document.createElement('div');
    msg.className = 'msg';
    msg.textContent = r.detail || (r.ok ? '' : '检查抛出异常');
    li.append(row, msg);
    selfListEl.appendChild(li);
  }
  const passed = all.length - failed.length;
  selfSummaryEl.className = 'selfcheck-summary ' + (failed.length ? 'fail' : 'pass');
  selfSummaryEl.textContent = failed.length
    ? `自检结果：${passed}/${all.length} 通过，${failed.length} 失败`
    : `自检结果：${passed}/${all.length} 全部通过（含 128×128 逐像素、边界、24KiB 存档与性能）`;
  document.body.dataset.selfcheck = failed.length ? 'fail' : 'pass';
  document.body.dataset.selfcheckPassed = String(passed);
  document.body.dataset.selfcheckTotal = String(all.length);
  document.title = failed.length
    ? `签批台自检失败 ${failed.length} 项`
    : `签批台自检全部通过 ${passed}/${all.length}`;
  return { passed, failed: failed.length, total: all.length };
}

function runSelfCheck() {
  selfSummaryEl.className = 'selfcheck-summary';
  selfSummaryEl.textContent = '自检运行中（含性能基准）…';
  selfListEl.innerHTML = '';
  // 检查套件全部同步：在模块执行阶段即完成渲染，保证无头浏览器加载后即可读到结果
  const results = runChecks();
  const canvasCheck = canvasReadbackCheck();
  const summary = renderSelfCheckResults([...results, canvasCheck]);
  window.__SIGNOFF_APP_SELFCHECK__ = summary;
  return summary;
}

btnSelfCheck.addEventListener('click', () => {
  try { runSelfCheck(); } catch (err) {
    selfSummaryEl.className = 'selfcheck-summary fail';
    selfSummaryEl.textContent = `自检执行异常：${err && err.message ? err.message : String(err)}`;
    document.body.dataset.selfcheck = 'fail';
  }
});

// ---------------------------------------------------------------------------
// 启动
// ---------------------------------------------------------------------------

render();
updateProbe(null);
log('欢迎使用签批层撤销台。可点击“▶ 一键演练题面流程”观看完整核验；也可直接在画布上拖动盖印、用 ⌘/Ctrl+Z 撤销。', '');
log(`核心架构：每笔落印只保存矩形参数（x,y,w,h,RGBA）；撤销=弹出命令并从确定性底层笔迹重放；新落印清空 redo 栈。`, '');
// 打开页面即自动运行一次完整自检，结果显示在右侧面板
runSelfCheck();
