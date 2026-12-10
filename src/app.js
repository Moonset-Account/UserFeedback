/**
 * src/app.js — interactive browser entry controller for index.html.
 *
 * Responsibilities:
 *   - boot the StampCropCompositor on the visible canvas with the public
 *     37x17 sample fixture (red left / blue right, black alpha-0.5 mask
 *     covering the middle except the two ends);
 *   - pointer/keyboard dragging of the stamp (position only; the pristine
 *     base canvas inside the compositor is never mutated);
 *   - size / alpha / stamp-geometry controls and the "restore original" path;
 *   - a manually triggered independent downstream sampling check;
 *   - expose window.__stampApp for automated integration tests.
 *
 * The render path itself performs zero canvas->CPU readback; the only pixel
 * reads in this file happen inside runDownstreamVerify() via the sampler.
 */

import { StampCropCompositor } from './compositor.js';
import { ReadbackMeter } from './readback-meter.js';
import { sampleCanvas, verifyCrop, verifyOriginal } from './downstream-sampler.js';
import { createSampleScene, createScene } from './model.js';

const $ = (id) => document.getElementById(id);

function boot() {
  const canvas = $('stamp-stage');
  const frame = $('stamp-frame');
  const frameLabel = $('stamp-frame-label');

  const meter = new ReadbackMeter().install();
  let scene = createSampleScene();
  const compositor = new StampCropCompositor(canvas, scene, { meter });
  let viewMode = 'crop'; // 'crop' | 'original'
  let dragging = false;
  let dragPointerId = null;
  let grabOffsetX = 0;
  let grabOffsetY = 0;

  // ---- DOM controls -------------------------------------------------------
  const sizeWInput = $('size-w');
  const sizeHInput = $('size-h');
  const xRange = $('stamp-x');
  const xNumber = $('stamp-x-num');
  const yRange = $('stamp-y');
  const yNumber = $('stamp-y-num');
  const wInput = $('stamp-w');
  const hInput = $('stamp-h');
  const alphaRange = $('stamp-alpha');
  const alphaNumber = $('stamp-alpha-num');
  const alphaReadout = $('alpha-readout');
  const verifyBox = $('verify-result');
  const originalBtn = $('btn-original');

  // ---- state -> UI sync ---------------------------------------------------
  function syncControls() {
    scene = compositor.getScene();
    const s = scene.stamp;
    sizeWInput.value = scene.width;
    sizeHInput.value = scene.height;

    xRange.min = String(-s.w);
    xRange.max = String(scene.width);
    xRange.value = String(s.x);
    xNumber.value = String(s.x);
    yRange.min = String(-s.h);
    yRange.max = String(scene.height);
    yRange.value = String(s.y);
    yNumber.value = String(s.y);
    wInput.value = s.w;
    hInput.value = s.h;
    alphaRange.value = String(s.alphaByte);
    alphaNumber.value = String(s.alphaByte);
    alphaReadout.textContent = `${(s.alphaByte / 255).toFixed(3)} (byte ${s.alphaByte})`;

    frame.style.left = `${(s.x / scene.width) * 100}%`;
    frame.style.top = `${(s.y / scene.height) * 100}%`;
    frame.style.width = `${(s.w / scene.width) * 100}%`;
    frame.style.height = `${(s.h / scene.height) * 100}%`;
    frameLabel.textContent = `印章蒙版 · 黑 α=${s.alphaByte} (${(s.alphaByte / 255).toFixed(2)})`;
    frame.dataset.alpha = String(s.alphaByte);
    frame.hidden = viewMode === 'original';

    $('canvas-meta').textContent = `${scene.width} × ${scene.height} backing px · CSS 缩放显示 · 左红 x<${scene.splitX} / 右蓝`;
    refreshStats();
  }

  function refreshStats() {
    const synth = meter.statsFor('synthesis');
    const down = meter.statsFor('downstream');
    $('stat-synth-calls').textContent = String(synth.calls);
    $('stat-synth-bytes').textContent = `${synth.bytes} B`;
    $('stat-down-calls').textContent = String(down.calls);
    $('stat-down-bytes').textContent = `${down.bytes} B`;
  }

  function setViewMode(mode) {
    viewMode = mode;
    originalBtn.textContent = mode === 'original' ? '↩ 返回裁切合成' : '还原原图';
    syncControls();
  }

  // ---- actions ------------------------------------------------------------
  function applyScene(next) {
    compositor.setScene(next);
    setViewMode('crop');
  }

  function applySize(width, height) {
    const w = Math.max(1, Math.min(8192, Math.floor(Number(width))));
    const h = Math.max(1, Math.min(8192, Math.floor(Number(height))));
    if (!Number.isFinite(w) || !Number.isFinite(h)) return;
    applyScene(createScene(w, h));
  }

  function resetSampleFixture() {
    applyScene(createSampleScene());
    verifyBox.innerHTML = '<p class="muted">已复位到公开样例：37×17，两端留空，中间黑色蒙版 α=128。点击「下游采样核对」查看逐像素结果。</p>';
  }

  function toggleOriginal() {
    if (viewMode === 'crop') {
      compositor.renderOriginal();
      setViewMode('original');
      verifyBox.innerHTML = '<p class="muted">当前显示的是不可变原图（左红右蓝、完全不透明）。拖动印章或点击「返回裁切合成」即可回到裁切结果；原图从未被改写。</p>';
    } else {
      compositor.render();
      setViewMode('crop');
    }
  }

  function runDownstreamVerify() {
    const current = compositor.getScene();
    const sample = sampleCanvas(canvas, { meter, phase: 'downstream' });
    let report;
    if (viewMode === 'original') {
      const r = verifyOriginal(sample, current);
      report = { kind: 'original', ...r };
    } else {
      const r = verifyCrop(sample, current, { alphaTolerance: 1 });
      report = { kind: 'crop', ...r };
    }
    renderVerifyReport(report, sample.byteLength);
    refreshStats();
    return report;
  }

  function renderVerifyReport(report, sampledBytes) {
    const badge = report.ok
      ? '<span class="badge badge-ok">核对通过</span>'
      : '<span class="badge badge-bad">发现偏差</span>';
    let html = `<div class="verify-head">${badge}<strong>${report.kind === 'original' ? '原图逐像素比对' : '裁切结果逐像素核对'}</strong></div>`;
    html += `<dl class="verify-grid">
      <dt>采样字节（下游读回）</dt><dd>${sampledBytes} B</dd>
      <dt>核对像素数</dt><dd>${report.checked}</dd>`;
    if (report.kind === 'crop') {
      html += `<dt>不一致像素</dt><dd class="${report.mismatchCount === 0 ? 'ok-text' : 'bad-text'}">${report.mismatchCount}</dd>
        <dt>覆盖像素 / 全零像素</dt><dd>${report.coveredCount} / ${report.zeroCount}</dd>
        <dt>覆盖区 alpha 范围</dt><dd>${report.alphaMin}–${report.alphaMax}</dd>
        <dt>alpha 分布</dt><dd class="hist">${formatHistogram(report.alphaHistogram)}</dd>`;
    } else {
      html += `<dt>不一致像素</dt><dd class="${report.mismatchCount === 0 ? 'ok-text' : 'bad-text'}">${report.mismatchCount}</dd>`;
    }
    html += '</dl>';
    if (!report.ok && report.mismatches?.length) {
      html += '<ul class="mismatch-list">' + report.mismatches.slice(0, 8).map((m) =>
        `<li>(${m.x},${m.y}) 实际 RGBA [${m.actual.join(',')}]；${m.problems.join('；')}</li>`).join('') + '</ul>';
    }
    verifyBox.innerHTML = html;
  }

  function formatHistogram(hist) {
    return Object.entries(hist).map(([a, n]) => `α=${a}×${n}`).join('，');
  }

  // ---- pointer dragging --------------------------------------------------
  function eventToBacking(e) {
    const rect = canvas.getBoundingClientRect();
    const x = ((e.clientX - rect.left) / rect.width) * scene.width;
    const y = ((e.clientY - rect.top) / rect.height) * scene.height;
    return { x, y };
  }

  canvas.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 && e.pointerType === 'mouse') return;
    e.preventDefault();
    const p = eventToBacking(e);
    const s = scene.stamp;
    const inside = p.x >= s.x && p.y >= s.y && p.x < s.x + s.w && p.y < s.y + s.h;
    grabOffsetX = inside ? p.x - s.x : s.w / 2;
    grabOffsetY = inside ? p.y - s.y : s.h / 2;
    dragging = true;
    dragPointerId = e.pointerId;
    canvas.classList.add('dragging');
    try { canvas.setPointerCapture(e.pointerId); } catch { /* synthetic or inactive pointer */ }
  });

  canvas.addEventListener('pointermove', (e) => {
    if (!dragging || e.pointerId !== dragPointerId) return;
    const p = eventToBacking(e);
    const nx = Math.round(p.x - grabOffsetX);
    const ny = Math.round(p.y - grabOffsetY);
    if (nx === scene.stamp.x && ny === scene.stamp.y) return;
    if (viewMode === 'original') {
      // Dragging leaves the pristine view and re-composites at the new spot.
      viewMode = 'crop';
      originalBtn.textContent = '还原原图';
      frame.hidden = false;
    }
    compositor.setStamp({ x: nx, y: ny });
    syncControls();
  });

  function endDrag(e) {
    if (!dragging) return;
    dragging = false;
    canvas.classList.remove('dragging');
    try {
      if (dragPointerId !== null) canvas.releasePointerCapture(dragPointerId);
    } catch { /* ignore */ }
    dragPointerId = null;
    if (e) e.preventDefault?.();
  }
  canvas.addEventListener('pointerup', endDrag);
  canvas.addEventListener('pointercancel', endDrag);

  canvas.addEventListener('keydown', (e) => {
    const step = e.shiftKey ? 10 : 1;
    const s = scene.stamp;
    let dx = 0;
    let dy = 0;
    if (e.key === 'ArrowLeft') dx = -step;
    else if (e.key === 'ArrowRight') dx = step;
    else if (e.key === 'ArrowUp') dy = -step;
    else if (e.key === 'ArrowDown') dy = step;
    else return;
    e.preventDefault();
    if (viewMode === 'original') {
      viewMode = 'crop';
      originalBtn.textContent = '还原原图';
      frame.hidden = false;
    }
    compositor.setStamp({ x: s.x + dx, y: s.y + dy });
    syncControls();
  });

  // ---- control wiring -----------------------------------------------------
  document.querySelectorAll('[data-size]').forEach((btn) => {
    btn.addEventListener('click', () => applySize(Number(btn.dataset.w), Number(btn.dataset.h)));
  });
  $('btn-apply-size').addEventListener('click', () => applySize(sizeWInput.value, sizeHInput.value));
  sizeHInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') applySize(sizeWInput.value, sizeHInput.value); });
  sizeWInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') applySize(sizeWInput.value, sizeHInput.value); });

  const bindPair = (range, number, key, parse) => {
    const handler = () => {
      const value = parse(number.value);
      if (Number.isFinite(value)) compositor.setStamp({ [key]: value });
      syncControls();
    };
    range.addEventListener('input', () => { number.value = range.value; handler(); });
    number.addEventListener('change', () => { range.value = number.value; handler(); });
  };
  bindPair(xRange, xNumber, 'x', (v) => Math.trunc(Number(v)));
  bindPair(yRange, yNumber, 'y', (v) => Math.trunc(Number(v)));
  bindPair(alphaRange, alphaNumber, 'alphaByte', (v) => Math.max(0, Math.min(255, Math.round(Number(v)))));

  wInput.addEventListener('change', () => {
    const v = Math.max(1, Math.min(8192, Math.floor(Number(wInput.value))));
    if (Number.isFinite(v)) compositor.setStamp({ w: v });
    syncControls();
  });
  hInput.addEventListener('change', () => {
    const v = Math.max(1, Math.min(8192, Math.floor(Number(hInput.value))));
    if (Number.isFinite(v)) compositor.setStamp({ h: v });
    syncControls();
  });

  $('btn-reset-sample').addEventListener('click', resetSampleFixture);
  originalBtn.addEventListener('click', toggleOriginal);
  $('btn-verify').addEventListener('click', runDownstreamVerify);

  // ---- display backdrop only (never touches canvas backing pixels) --------
  const shell = $('canvas-shell');
  document.querySelectorAll('[data-backdrop]').forEach((btn) => {
    btn.addEventListener('click', () => {
      shell.classList.remove('backdrop-light', 'backdrop-dark');
      const mode = btn.dataset.backdrop;
      if (mode === 'light') shell.classList.add('backdrop-light');
      if (mode === 'dark') shell.classList.add('backdrop-dark');
      document.querySelectorAll('[data-backdrop]').forEach((b) => b.classList.toggle('active', b === btn));
    });
  });

  // ---- test / automation API ---------------------------------------------
  window.__stampApp = Object.freeze({
    version: '1.0.0',
    canvas,
    getScene: () => compositor.getScene(),
    getViewMode: () => viewMode,
    setSize: (w, h) => { applySize(w, h); return compositor.getScene(); },
    setStamp: (patch) => { compositor.setStamp(patch); syncControls(); return compositor.getScene(); },
    resetFixture: () => { resetSampleFixture(); return compositor.getScene(); },
    restoreOriginal: () => {
      if (viewMode !== 'original') toggleOriginal();
      return { mode: viewMode };
    },
    showComposite: () => {
      if (viewMode === 'original') toggleOriginal();
      return { mode: viewMode };
    },
    verifyNow: runDownstreamVerify,
    getReadbackStats: () => ({
      synthesis: meter.statsFor('synthesis'),
      downstream: meter.statsFor('downstream'),
      all: meter.allStats(),
    }),
    // Exposed for the headless CDP/runner diagnostics if needed.
    _meter: meter,
  });

  syncControls();
  verifyBox.innerHTML = '<p class="muted">页面已按公开样例合成 37×17 画幅。点击 <strong>「下游采样核对」</strong> 可由独立采样器逐像素读取画布并比对规格（合成路径本身读回字节为 0）。</p>';
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', boot, { once: true });
} else {
  boot();
}
