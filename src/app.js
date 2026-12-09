/*
 * app.js — 页面交互：合成预览图、拖拽标记半开矩形、按倍率导出并逐像素核验。
 * 全部计算在本地完成，无网络、无存储。
 */
(function () {
  'use strict';

  const R = window.RedactCore;
  const CSS_W = 640, CSS_H = 480;

  const preview = document.getElementById('preview');
  const exportedCanvas = document.getElementById('exported');
  const scaleSel = document.getElementById('scale');
  const fillColorInput = document.getElementById('fillColor');
  const rectListEl = document.getElementById('rectList');
  const rectCountEl = document.getElementById('rectCount');
  const resultEl = document.getElementById('result');
  const downloadEl = document.getElementById('download');

  /** @type {Array<{x0:number,y0:number,x1:number,y1:number}>} */
  const rects = [];
  let dragStart = null;
  let dragCurrent = null;

  /* ---------- 合成预览场景（确定性，纯本地生成） ---------- */
  function drawScene(ctx, w, h) {
    const grad = ctx.createLinearGradient(0, 0, w, h);
    grad.addColorStop(0, '#dfe9f5');
    grad.addColorStop(1, '#f7e8d0');
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, w, h);

    ctx.strokeStyle = 'rgba(80, 80, 80, 0.25)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let x = 0; x <= w; x += 20) { ctx.moveTo(x + 0.5, 0); ctx.lineTo(x + 0.5, h); }
    for (let y = 0; y <= h; y += 20) { ctx.moveTo(0, y + 0.5); ctx.lineTo(w, y + 0.5); }
    ctx.stroke();

    for (let k = 0; k < 12; k++) {
      ctx.fillStyle = 'hsl(' + (k * 30) + ', 60%, 60%)';
      ctx.beginPath();
      ctx.arc(60 + (k % 6) * 100, 90 + Math.floor(k / 6) * 260, 28 + (k % 3) * 8, 0, Math.PI * 2);
      ctx.fill();
    }

    ctx.fillStyle = '#4a4a4a';
    for (let row = 0; row < 6; row++) {
      const y = 190 + row * 16;
      let x = 40;
      for (let seg = 0; seg < 5; seg++) {
        const len = 30 + ((row * 31 + seg * 17) % 60);
        ctx.fillRect(x, y, len, 8);
        x += len + 12;
      }
    }
  }

  function redrawPreview() {
    const ctx = preview.getContext('2d');
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    drawScene(ctx, CSS_W, CSS_H);

    ctx.save();
    for (const r of rects) drawRectOverlay(ctx, r);
    if (dragStart && dragCurrent) {
      drawRectOverlay(ctx, normalizeRect(dragStart, dragCurrent));
    }
    ctx.restore();
  }

  function drawRectOverlay(ctx, r) {
    ctx.fillStyle = 'rgba(255, 0, 0, 0.25)';
    ctx.fillRect(r.x0, r.y0, r.x1 - r.x0, r.y1 - r.y0);
    ctx.strokeStyle = 'rgba(200, 0, 0, 0.9)';
    ctx.setLineDash([4, 3]);
    ctx.strokeRect(r.x0, r.y0, r.x1 - r.x0, r.y1 - r.y0);
    ctx.setLineDash([]);
  }

  function normalizeRect(a, b) {
    return {
      x0: Math.min(a.x, b.x),
      y0: Math.min(a.y, b.y),
      x1: Math.max(a.x, b.x),
      y1: Math.max(a.y, b.y),
    };
  }

  function canvasPos(evt) {
    const box = preview.getBoundingClientRect();
    return {
      x: (evt.clientX - box.left) * (CSS_W / box.width),
      y: (evt.clientY - box.top) * (CSS_H / box.height),
    };
  }

  /* ---------- 标记列表 UI ---------- */
  function refreshList() {
    rectCountEl.textContent = String(rects.length);
    rectListEl.textContent = '';
    rects.forEach(function (r, i) {
      const li = document.createElement('li');
      const label = document.createElement('span');
      label.textContent = (i + 1) + '. [' + r.x0.toFixed(2) + ',' + r.y0.toFixed(2) +
        ') → [' + r.x1.toFixed(2) + ',' + r.y1.toFixed(2) + ')';
      const del = document.createElement('button');
      del.type = 'button';
      del.textContent = '删除';
      del.addEventListener('click', function () {
        rects.splice(i, 1);
        refreshList();
        redrawPreview();
      });
      li.appendChild(label);
      li.appendChild(del);
      rectListEl.appendChild(li);
    });
  }

  /* ---------- 拖拽添加标记 ---------- */
  preview.addEventListener('mousedown', function (evt) {
    dragStart = canvasPos(evt);
    dragCurrent = dragStart;
  });
  preview.addEventListener('mousemove', function (evt) {
    if (!dragStart) return;
    dragCurrent = canvasPos(evt);
    redrawPreview();
  });
  window.addEventListener('mouseup', function (evt) {
    if (!dragStart) return;
    dragCurrent = canvasPos(evt);
    const r = normalizeRect(dragStart, dragCurrent);
    dragStart = null;
    dragCurrent = null;
    if (r.x1 - r.x0 > 0 && r.y1 - r.y0 > 0) {
      rects.push(r);
      refreshList();
    }
    redrawPreview();
  });

  /* ---------- 控件 ---------- */
  document.getElementById('addSample').addEventListener('click', function () {
    const sample = R.makeClusteredRects(20261209, 32, CSS_W, CSS_H);
    for (const r of sample) rects.push(r);
    refreshList();
    redrawPreview();
  });

  document.getElementById('clearRects').addEventListener('click', function () {
    rects.length = 0;
    refreshList();
    redrawPreview();
  });

  scaleSel.addEventListener('change', redrawPreview);

  function fillColor() {
    const hex = fillColorInput.value; // '#rrggbb'
    return [
      parseInt(hex.slice(1, 3), 16),
      parseInt(hex.slice(3, 5), 16),
      parseInt(hex.slice(5, 7), 16),
      255,
    ];
  }

  /* ---------- 导出并逐像素核验 ---------- */
  document.getElementById('exportBtn').addEventListener('click', function () {
    const scale = parseFloat(scaleSel.value);
    const fill = fillColor();
    const physW = Math.round(CSS_W * scale);
    const physH = Math.round(CSS_H * scale);

    // 1) 按倍率渲染原始场景
    const off = document.createElement('canvas');
    off.width = physW;
    off.height = physH;
    const octx = off.getContext('2d');
    octx.setTransform(scale, 0, 0, scale, 0, 0);
    drawScene(octx, CSS_W, CSS_H);
    const original = octx.getImageData(0, 0, physW, physH);
    const originalImage = { width: physW, height: physH, data: original.data };

    // 2) 像素级精确遮盖（整数像素写入，不做半透明边缘）
    const redacted = R.applyRedaction(originalImage, rects, scale, fill);

    // 3) 独立逐像素核验
    const v = R.verifyRedaction(originalImage, redacted, rects, scale, fill);

    // 4) 展示导出图
    exportedCanvas.width = physW;
    exportedCanvas.height = physH;
    const ectx = exportedCanvas.getContext('2d');
    ectx.putImageData(new ImageData(redacted.data, physW, physH), 0, 0);
    downloadEl.href = exportedCanvas.toDataURL('image/png');

    const lines = [
      '倍率: ' + scale + '，物理尺寸: ' + physW + '×' + physH + '，标记数: ' + rects.length,
      '遮盖写入像素数（含重叠重复计数）: ' + redacted.paintedPixels,
      '逐像素核验：',
      '  泄漏（应遮未遮）: ' + v.leakedCount + (v.leakedCount ? '  样本 ' + JSON.stringify(v.leaked.slice(0, 5)) : ''),
      '  误伤（公开像素被改）: ' + v.corruptedCount + (v.corruptedCount ? '  样本 ' + JSON.stringify(v.corrupted.slice(0, 5)) : ''),
      v.leakedCount === 0 && v.corruptedCount === 0 ? '结论：通过。' : '结论：未通过！',
    ];
    resultEl.textContent = lines.join('\n');
    resultEl.className = (v.leakedCount === 0 && v.corruptedCount === 0) ? 'ok' : 'bad';
  });

  /* ---------- 内置自检 ---------- */
  document.getElementById('selfTestBtn').addEventListener('click', function () {
    const res = window.SelfTest.run();
    resultEl.textContent = res.lines.join('\n');
    resultEl.className = res.fail === 0 ? 'ok' : 'bad';
  });

  redrawPreview();
})();
