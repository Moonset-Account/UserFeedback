// src/app.js
// 页面主逻辑：并排显示同时间戳双帧、三个选框、放大标注（正确/缺陷对照）、
// 实时字节统计。全部数据来自本地合成 NV12，无任何网络请求。

import { FRAME_WIDTH, FRAME_HEIGHT, createFramePair, readPixelYUV } from './nv12.js';
import { isPortrait, mapViewRectToSource, viewToSource } from './orientation.js';
import { planSegments, sampleRegions, legacySlabRead, chromaBlocksOfRect } from './sampler.js';
import {
  renderViewCorrect, renderZoomCorrect, renderZoomBuggyChroma, yuvToRgb,
} from './renderer.js';
import { GROUPS, EDGE_PRESETS, DEFAULT_ORIGIN } from './presets.js';

const DISPLAY_SCALE = 14; // 36x24 视图放大到屏幕的倍数（像素风，最近邻）
const ZOOM_SCALE = 16;

const state = {
  pair: createFramePair(),
  group: GROUPS[0],
  edgePreset: null, // 选中边界场景时非 null
  zoomBoxId: null,
  buggy: false,
};

function $(sel) { return document.querySelector(sel); }

function activeConfig() {
  if (state.edgePreset) {
    const p = state.edgePreset;
    return {
      frameA: { orientation: p.orientation, viewOrigin: { ...p.viewOrigin } },
      frameB: { orientation: p.orientation, viewOrigin: { ...p.viewOrigin } },
      boxes: p.boxes,
      budgetPerFrame: null,
      id: p.id,
      label: p.label,
    };
  }
  return state.group;
}

function viewDims(orientation) {
  return isPortrait(orientation) ? { w: 24, h: 36 } : { w: 36, h: 24 };
}

/** 把视图矩形映射为某帧的原生矩形。 */
function toSourceRects(cfg, frameKey) {
  const fcfg = cfg[frameKey];
  return cfg.boxes.map((b) => ({
    id: b.id,
    rect: mapViewRectToSource(b, fcfg.orientation, fcfg.viewOrigin, FRAME_WIDTH, FRAME_HEIGHT),
    viewRect: b,
  }));
}

function drawFramePanel(panelEl, frame, frameKey, cfg) {
  const fcfg = cfg[frameKey];
  const { w: vw, h: vh } = viewDims(fcfg.orientation);

  // --- 主视图（离屏 ImageData 再放大绘制，保持像素风） ---
  const off = document.createElement('canvas');
  off.width = vw; off.height = vh;
  const offCtx = off.getContext('2d');
  const offImage = offCtx.createImageData(vw, vh);
  renderViewCorrect(frame, fcfg.orientation, fcfg.viewOrigin, offImage);
  offCtx.putImageData(offImage, 0, 0);

  const canvas = panelEl.querySelector('.frame-canvas');
  canvas.width = vw * DISPLAY_SCALE;
  canvas.height = vh * DISPLAY_SCALE;
  const ctx = canvas.getContext('2d');
  ctx.imageSmoothingEnabled = false;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(off, 0, 0, canvas.width, canvas.height);

  // --- 选框叠加（视图坐标 -> 屏幕像素） ---
  for (const b of cfg.boxes) {
    ctx.strokeStyle = '#ffd54a';
    ctx.lineWidth = 2;
    ctx.strokeRect(b.x * DISPLAY_SCALE, b.y * DISPLAY_SCALE,
      b.width * DISPLAY_SCALE, b.height * DISPLAY_SCALE);
    ctx.fillStyle = 'rgba(255,213,74,0.9)';
    ctx.font = '12px monospace';
    ctx.fillText(b.id, b.x * DISPLAY_SCALE + 3, b.y * DISPLAY_SCALE + 13);
  }

  // --- 色度块网格（可观察 2x2 边界） ---
  if ($('#toggle-grid').checked) {
    ctx.strokeStyle = 'rgba(255,255,255,0.18)';
    ctx.lineWidth = 1;
    for (let gx = 0; gx <= vw; gx += 2) {
      ctx.beginPath();
      ctx.moveTo(gx * DISPLAY_SCALE + 0.5, 0);
      ctx.lineTo(gx * DISPLAY_SCALE + 0.5, canvas.height);
      ctx.stroke();
    }
    for (let gy = 0; gy <= vh; gy += 2) {
      ctx.beginPath();
      ctx.moveTo(0, gy * DISPLAY_SCALE + 0.5);
      ctx.lineTo(canvas.width, gy * DISPLAY_SCALE + 0.5);
      ctx.stroke();
    }
  }

  // --- 信息行 ---
  const mapped = toSourceRects(cfg, frameKey);
  const plan = planSegments(mapped.map((m) => m.rect), frame.width, frame.height);
  const legacy = legacySlabRead(frame, mapped[0].rect, isPortrait(fcfg.orientation));
  panelEl.querySelector('.frame-meta').innerHTML = `
    <div>朝向：<code>${fcfg.orientation}</code> ｜ 视图窗口原点：<code>(${fcfg.viewOrigin.x},${fcfg.viewOrigin.y})</code></div>
    <div>精确采样：Y=<b>${plan.yBytes}B</b> UV=<b>${plan.uvBytes}B</b> 合计=<b class="good">${plan.totalBytes}B</b>
      ｜ 旧整片读取：<b class="bad">${legacy.bytes}B</b></div>
    <div class="rect-list">${mapped.map((m) => {
      const r = m.rect;
      const cb = chromaBlocksOfRect(r);
      return `<span class="chip">${m.id}: 原生(${r.x},${r.y}) ${r.width}x${r.height}${r.clipped ? ' [裁剪]' : ''}
        色度块 cx${cb.cx0}..${cb.cx1 - 1}/cy${cb.cy0}..${cb.cy1 - 1}</span>`;
    }).join('')}</div>`;

  // 点击选框 -> 放大标注
  canvas.onclick = (ev) => {
    const rect = canvas.getBoundingClientRect();
    const vx = Math.floor((ev.clientX - rect.left) / DISPLAY_SCALE);
    const vy = Math.floor((ev.clientY - rect.top) / DISPLAY_SCALE);
    const hit = cfg.boxes.find((b) =>
      vx >= b.x && vx < b.x + b.width && vy >= b.y && vy < b.y + b.height);
    if (hit) {
      state.zoomBoxId = hit.id;
      renderZoom(frameKey, frame, cfg);
    }
  };

  // 悬停显示该屏幕像素对应的本帧原始 Y/U/V
  canvas.onmousemove = (ev) => {
    const rect = canvas.getBoundingClientRect();
    const vx = Math.floor((ev.clientX - rect.left) / DISPLAY_SCALE);
    const vy = Math.floor((ev.clientY - rect.top) / DISPLAY_SCALE);
    if (vx < 0 || vy < 0 || vx >= vw || vy >= vh) return;
    const src = viewToSource({ x: vx, y: vy }, fcfg.orientation, vw, vh);
    const fx = src.x + fcfg.viewOrigin.x;
    const fy = src.y + fcfg.viewOrigin.y;
    const info = panelEl.querySelector('.hover-info');
    if (fx < 0 || fy < 0 || fx >= frame.width || fy >= frame.height) {
      info.textContent = `视图(${vx},${vy}) -> 原生(${fx},${fy}) 越界（渲染为占位灰，不借数据）`;
      return;
    }
    const yuv = readPixelYUV(frame, fx, fy);
    const rgb = yuvToRgb(yuv.y, yuv.u, yuv.v);
    info.textContent = `视图(${vx},${vy}) -> 原生(${fx},${fy}) ｜ 本帧 Y=${yuv.y} U=${yuv.u} V=${yuv.v} ｜ RGB=(${rgb.r},${rgb.g},${rgb.b})`;
  };

  return plan;
}

function renderZoom(frameKey, frame, cfg) {
  const host = $(`#zoom-${frameKey}`);
  const mapped = toSourceRects(cfg, frameKey);
  const target = mapped.find((m) => m.id === state.zoomBoxId) || mapped[0];
  const r = target.rect;
  if (r.width === 0 || r.height === 0) {
    host.innerHTML = `<div class="zoom-empty">选框 ${target.id} 完全在帧外，无数据可放大（复制 0 字节）</div>`;
    return;
  }
  const canvas = document.createElement('canvas');
  canvas.width = r.width * ZOOM_SCALE;
  canvas.height = r.height * ZOOM_SCALE;
  const ctx = canvas.getContext('2d');
  const img = ctx.createImageData(canvas.width, canvas.height);
  if (state.buggy) {
    renderZoomBuggyChroma(frame, r, ZOOM_SCALE, img);
  } else {
    renderZoomCorrect(frame, r, ZOOM_SCALE, img);
  }
  ctx.putImageData(img, 0, 0);

  // 色度块边界竖线（每 2 个原生像素），起点按原生 x 奇偶对齐
  ctx.strokeStyle = 'rgba(255,255,255,0.35)';
  ctx.lineWidth = 1;
  for (let sx = 0; sx <= r.width; sx++) {
    if (((r.x + sx) & 1) === 0) {
      ctx.beginPath();
      ctx.moveTo(sx * ZOOM_SCALE + 0.5, 0);
      ctx.lineTo(sx * ZOOM_SCALE + 0.5, canvas.height);
      ctx.stroke();
    }
  }
  for (let sy = 0; sy <= r.height; sy++) {
    if (((r.y + sy) & 1) === 0) {
      ctx.beginPath();
      ctx.moveTo(0, sy * ZOOM_SCALE + 0.5);
      ctx.lineTo(canvas.width, sy * ZOOM_SCALE + 0.5);
      ctx.stroke();
    }
  }

  const cb = chromaBlocksOfRect(r);
  host.innerHTML = `
    <div class="zoom-head">${frameKey} ｜ 选框 ${target.id} ｜ 原生矩形 (${r.x},${r.y}) ${r.width}x${r.height}
      ｜ 模式：<b class="${state.buggy ? 'bad' : 'good'}">${state.buggy ? '旧缺陷路径（色度取错邻块）' : '正确路径（本帧 Y/U/V）'}</b></div>
    <div class="zoom-canvas-wrap"></div>
    <div class="zoom-foot">色度块 cx:${cb.cx0}..${cb.cx1 - 1} cy:${cb.cy0}..${cb.cy1 - 1}
      ｜ 垂直跨块=${cb.crossesVerticalBlockBoundary} 水平跨块=${cb.crossesHorizontalBlockBoundary}</div>`;
  host.querySelector('.zoom-canvas-wrap').appendChild(canvas);
}

function renderStats(cfg) {
  const rows = [];
  let totalBoth = 0;
  for (const key of ['frameA', 'frameB']) {
    const frame = state.pair[key];
    const mapped = toSourceRects(cfg, key);
    const { totalBytes, plan } = sampleRegions(frame, mapped.map((m) => m.rect));
    const legacy = legacySlabRead(frame, mapped[0].rect, isPortrait(cfg[key].orientation));
    totalBoth += totalBytes;
    rows.push({ key, totalBytes, y: plan.yBytes, uv: plan.uvBytes, legacy: legacy.bytes });
  }
  const budget = cfg.budgetPerFrame;
  $('#stats-body').innerHTML = rows.map((row) => `
    <tr>
      <td>${row.key}</td>
      <td>${row.y} B</td>
      <td>${row.uv} B</td>
      <td class="good">${row.totalBytes} B${budget ? `（预算 ${budget}B）` : ''}</td>
      <td class="bad">${row.legacy} B</td>
      <td>${((1 - row.totalBytes / row.legacy) * 100).toFixed(1)}%</td>
    </tr>`).join('');
  $('#stats-summary').textContent = budget
    ? `双帧精确复制合计 ${totalBoth}B（预算 ${budget * 2}B）；旧路径双帧合计 ${rows[0].legacy * 2}B（题面 1764B/帧）。`
    : `边界场景：双帧精确复制合计 ${totalBoth}B；旧路径双帧合计 ${rows[0].legacy * 2}B。`;
}

function renderAll() {
  const cfg = activeConfig();
  $('#scenario-title').textContent = cfg.label;
  const planA = drawFramePanel($('#panel-A'), state.pair.frameA, 'frameA', cfg);
  const planB = drawFramePanel($('#panel-B'), state.pair.frameB, 'frameB', cfg);
  renderZoom('frameA', state.pair.frameA, cfg);
  renderZoom('frameB', state.pair.frameB, cfg);
  renderStats(cfg);
  // 预算断言直接显示在页面上（与自动化测试同一数字）
  const budgetLine = $('#budget-line');
  if (cfg.budgetPerFrame) {
    const okA = planA.totalBytes <= cfg.budgetPerFrame;
    const okB = planB.totalBytes <= cfg.budgetPerFrame;
    budgetLine.className = okA && okB ? 'budget pass' : 'budget fail';
    budgetLine.textContent = `预算核验：帧A ${planA.totalBytes}B、帧B ${planB.totalBytes}B，上限 ${cfg.budgetPerFrame}B —— ${okA && okB ? '通过 ✓' : '失败 ✗'}`;
  } else {
    budgetLine.className = 'budget neutral';
    budgetLine.textContent = '预算核验：当前为边界场景，无组预算；以 0 字节/裁剪规则为准。';
  }
}

function buildControls() {
  const groupSel = $('#group-select');
  GROUPS.forEach((g, i) => {
    const opt = document.createElement('option');
    opt.value = String(i);
    opt.textContent = g.label;
    groupSel.appendChild(opt);
  });
  Object.entries(EDGE_PRESETS).forEach(([key, p], i) => {
    const opt = document.createElement('option');
    opt.value = `edge-${i}`;
    opt.textContent = `边界场景：${p.label}`;
    groupSel.appendChild(opt);
  });
  groupSel.onchange = () => {
    const v = groupSel.value;
    if (v.startsWith('edge-')) {
      state.edgePreset = Object.values(EDGE_PRESETS)[Number(v.split('-')[1])];
    } else {
      state.edgePreset = null;
      state.group = GROUPS[Number(v)];
    }
    state.zoomBoxId = null;
    renderAll();
  };

  $('#toggle-grid').onchange = renderAll;
  $('#toggle-buggy').onchange = (ev) => {
    state.buggy = ev.target.checked;
    renderAll();
  };
  $('#btn-regenerate').onclick = () => {
    const seedA = 1 + Math.floor(Math.random() * 1000);
    const seedB = 1 + Math.floor(Math.random() * 1000);
    state.pair = createFramePair(seedA, seedB);
    renderAll();
  };
}

export function boot() {
  buildControls();
  renderAll();
}
