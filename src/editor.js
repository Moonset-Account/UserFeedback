/**
 * 双轨剪辑页控制器（浏览器入口脚本，ES Module）。
 *
 * 设计要点（对应题面四条验收线）：
 *  1. 区间/静音带数据同步可用 → 首屏立即渲染全部 6 条静音带，不等波形包；
 *  2. 每条轨道行高使用公开高度（A=64 / B=96）固定保留，波形画布绝对填充，
 *     迟到波形只重绘画布，不参与文档流撑高 → 下一行播放头 Y 差恒为 0（≤1px）；
 *     另提供 legacy-flow 对照模式，复现“波形到达撑高轨道、推下 B 轨带尾”的旧缺陷；
 *  3. 每轨独立保存选中区间与记忆时刻，换轨切换后原样恢复；
 *  4. 覆盖数使用半开 [start,end) 语义（见 src/model.js），t=4 → 2。
 *
 * 对外暴露 window.DTE，供浏览器测试套件与 CDP 核验脚本驱动。
 */

import { SAMPLE_INPUT } from './sample-input.js';
import {
  coverageAt,
  activeIntervals,
  boundaryAt,
  formatTime,
  timeToX,
  xToTime,
  isYStable,
} from './model.js';
import { createTrackStore } from './state.js';
import { buildWaveformPackets, schedulePackets } from './waveform.js';

const INIT_TS = performance.now();
const input = SAMPLE_INPUT;
const pps = input.pixelsPerSecond;
const duration = input.duration;
const TRACK_IDS = input.tracks.map((t) => t.id);

/* ---------------- DOM 引用 ---------------- */
const $ = (id) => document.getElementById(id);
const dom = {
  timeline: $('timeline'),
  timelineInner: $('timeline-inner'),
  timelineViewport: $('timeline-viewport'),
  gutter: $('gutter'),
  ruler: $('ruler'),
  lanes: $('lanes'),
  playhead: $('playhead'),
  playheadHead: $('playhead-head'),
  playheadKnob: $('playhead-knob'),
  timeScrub: $('time-scrub'),
  timeReadout: $('time-readout'),
  btnPlay: $('btn-play'),
  btnRestart: $('btn-restart'),
  btnReplayWave: $('btn-replay-wave'),
  coverageCard: $('coverage-card'),
  coverageLabel: $('coverage-label'),
  coverageReadout: $('coverage-readout'),
  intervalList: $('interval-list'),
  selectionReadout: $('selection-readout'),
  layoutMode: $('layout-mode'),
  geometryChip: $('geometry-chip'),
  playheadY: $('playhead-y-readout'),
  geometryDelta: $('geometry-delta'),
  clsReadout: $('cls-readout'),
  fpsReadout: $('fps-readout'),
  waveCount: { A: $('wave-count-A'), B: $('wave-count-B') },
  waveDot: { A: $('wave-dot-A'), B: $('wave-dot-B') },
  waveStatus: { A: $('wave-status-A'), B: $('wave-status-B') },
};

/* ---------------- 状态 ---------------- */
const store = createTrackStore(input.tracks, { duration, initialTime: 4, initialTrackId: 'A' });
let layoutMode = 'reserved'; // 'reserved'（修复） | 'legacy-flow'（旧缺陷对照）
let playing = false;
let playLastTs = 0;
let bandsReadyMs = 0;
let firstPacketAtMs = null;
let settledAtMs = null;

const trackViews = new Map(); // trackId -> { laneEl, canvas, ro, segments, arrived, transport }
const emitter = new Map();

function emit(event, payload) {
  for (const fn of emitter.get(event) ?? []) {
    try { fn(payload); } catch (err) { console.error('[DTE] listener error', err); }
  }
}

/* ---------------- 小工具 ---------------- */
function hexToAlpha(hex, alpha) {
  const h = hex.replace('#', '');
  const r = parseInt(h.slice(0, 2), 16);
  const g = parseInt(h.slice(2, 4), 16);
  const b = parseInt(h.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function round2(n) {
  const v = Math.round(n * 100) / 100;
  return Object.is(v, -0) ? 0 : v;
}

function trackById(id) {
  return input.tracks.find((t) => t.id === id);
}

/* ---------------- 性能/FPS 采样 ---------------- */
const fpsStats = { gaps: [], frames: 0, windowStart: performance.now(), fps: 0, lastTs: 0 };
function startFpsLoop() {
  function frame(now) {
    if (fpsStats.lastTs) {
      const gap = now - fpsStats.lastTs;
      fpsStats.gaps.push(gap);
      if (fpsStats.gaps.length > 240) fpsStats.gaps.shift();
    }
    fpsStats.lastTs = now;
    fpsStats.frames += 1;
    if (now - fpsStats.windowStart >= 500) {
      fpsStats.fps = Math.round((fpsStats.frames * 1000) / (now - fpsStats.windowStart));
      fpsStats.frames = 0;
      fpsStats.windowStart = now;
      dom.fpsReadout.textContent = String(fpsStats.fps);
      dom.fpsReadout.dataset.fps = String(fpsStats.fps);
    }

    if (playing) {
      // 钳制单帧步进，避免后台切回时播放头跳跃；低帧率环境下也尽量贴近真实时间
      const dt = Math.min(0.25, (now - playLastTs) / 1000);
      playLastTs = now;
      const next = Math.min(duration, store.getState().time + dt);
      store.setTime(next);
      renderPlayhead();
      if (next >= duration) pausePlayback();
    } else {
      playLastTs = now;
    }
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
}

function summarizeGaps(gaps, durationMs) {
  const sorted = [...gaps].sort((a, b) => a - b);
  const p95 = sorted.length ? sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * 0.95))] : null;
  const avg = gaps.length ? gaps.reduce((s, g) => s + g, 0) / gaps.length : null;
  return {
    sampledFrames: gaps.length,
    fps: durationMs > 0 ? Math.round((gaps.length * 1000) / durationMs) : fpsStats.fps,
    avgFrameMs: avg == null ? null : round2(avg),
    p95FrameMs: p95 == null ? null : round2(p95),
    maxFrameMs: sorted.length ? round2(sorted[sorted.length - 1]) : null,
    longFramesOver50ms: gaps.filter((g) => g > 50).length,
  };
}

/** 开启一个干净的帧采样窗口（清空历史间隔）。 */
function beginFpsSample() {
  fpsStats.gaps.length = 0;
  fpsStats.lastTs = 0; // 避免把清空前的时间差计入首帧
}

/** 采样 durationMs 毫秒内的真实 rAF 帧间隔并返回统计。 */
async function sampleFps(durationMs = 1000) {
  beginFpsSample();
  const started = performance.now();
  await new Promise((resolve) => setTimeout(resolve, durationMs));
  return summarizeGaps(fpsStats.gaps, performance.now() - started);
}

function getPerfStats() {
  return {
    fps: fpsStats.fps,
    ...summarizeGaps(fpsStats.gaps, 0),
    bandsReadyMs: round2(bandsReadyMs),
    firstPacketAtMs: firstPacketAtMs == null ? null : round2(firstPacketAtMs),
    settledAtMs: settledAtMs == null ? null : round2(settledAtMs),
  };
}

/* ---------------- 布局偏移（CLS）观测 ---------------- */
let clsTotal = 0;
let clsWindow = 0;
try {
  const po = new PerformanceObserver((list) => {
    for (const entry of list.getEntries()) {
      if (entry.entryType === 'layout-shift' && !entry.hadRecentInput) {
        clsTotal += entry.value;
        clsWindow += entry.value;
        dom.clsReadout.textContent = clsTotal.toFixed(3);
        dom.clsReadout.dataset.cls = String(round2(clsTotal));
      }
    }
  });
  po.observe({ type: 'layout-shift', buffered: true });
} catch (err) {
  console.warn('[DTE] PerformanceObserver layout-shift 不可用', err);
}

/* ---------------- DOM 构建：标尺 ---------------- */
function buildRuler() {
  const frag = document.createDocumentFragment();
  for (let i = 0; i <= duration * 2; i += 1) {
    const t = i / 2;
    const major = Number.isInteger(t);
    const tick = document.createElement('span');
    tick.className = `ruler__tick${major ? ' ruler__tick--major' : ''}`;
    tick.style.left = `${timeToX(t, pps)}px`;
    tick.dataset.time = String(t);
    frag.appendChild(tick);
    if (major) {
      const label = document.createElement('span');
      label.className = 'ruler__label';
      label.style.left = `${timeToX(t, pps)}px`;
      label.textContent = `${t}s`;
      frag.appendChild(label);
    }
  }
  // 标尺点击/拖拽 scrub（挂在 ruler 上，播放头手柄不拦截）
  bindScrubSurface(dom.ruler, () => store.activeTrackId);
  dom.ruler.appendChild(frag);
}

/* ---------------- DOM 构建：轨道头 + 泳道 + 静音带 + 画布 ---------------- */
function buildTracks() {
  const gutterPh = dom.gutter.querySelector('.gutter__ph');

  for (const track of input.tracks) {
    const h = track.publicHeight;

    // 左侧轨道头（高度与泳道严格一致）
    const gutterCell = document.createElement('div');
    gutterCell.className = 'gutter__track';
    gutterCell.dataset.trackId = track.id;
    gutterCell.style.height = `${h}px`;
    gutterCell.setAttribute('role', 'button');
    gutterCell.tabIndex = 0;
    gutterCell.setAttribute('aria-label', `切换到${track.name}，公开高度 ${h} 像素`);
    gutterCell.innerHTML = `
      <span class="gutter__track-name">
        <span class="dot" style="background:${track.intervals[0].color}"></span>${track.name}
      </span>
      <span class="gutter__track-meta">公开高 <b data-gutter-height="${track.id}">${h}px</b>
        <span class="meta-extra">· 区间 ${track.intervals.length}</span></span>
      <span class="gutter__chip" data-gutter-coverage="${track.id}" data-coverage="0">覆盖 0</span>
    `;
    gutterCell.addEventListener('click', () => selectTrack(track.id));
    gutterCell.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); selectTrack(track.id); }
    });
    dom.gutter.insertBefore(gutterCell, gutterPh);

    // 泳道
    const lane = document.createElement('div');
    lane.className = 'lane';
    lane.id = `lane-${track.id}`;
    lane.dataset.trackId = track.id;
    lane.dataset.publicHeight = String(h);
    lane.style.height = `${h}px`; // 公开保留高度：波形到达前后恒定
    lane.style.setProperty('--track-h', `${h}px`);
    lane.setAttribute('aria-label', `${track.name}时间轴泳道，保留高度 ${h} 像素`);

    const grid = document.createElement('div');
    grid.className = 'lane__grid';
    lane.appendChild(grid);

    const canvas = document.createElement('canvas');
    canvas.className = 'wave-canvas';
    canvas.id = `wave-canvas-${track.id}`;
    canvas.dataset.trackId = track.id;
    canvas.setAttribute('aria-hidden', 'true');
    lane.appendChild(canvas);

    const pending = document.createElement('span');
    pending.className = 'wave-pending';
    pending.id = `wave-pending-${track.id}`;
    pending.textContent = `波形包待到达 0/${track.intervals.length}`;
    lane.appendChild(pending);

    // 静音带：区间元数据就绪即可绘制（同步），不等待波形
    for (const iv of track.intervals) {
      const band = document.createElement('div');
      band.className = 'band';
      band.id = `band-${iv.id}`;
      band.dataset.trackId = track.id;
      band.dataset.intervalId = iv.id;
      band.dataset.start = String(iv.start);
      band.dataset.end = String(iv.end);
      band.style.left = `${timeToX(iv.start, pps)}px`;
      band.style.width = `${(iv.end - iv.start) * pps}px`;
      band.style.setProperty('--band-color', iv.color);
      band.style.setProperty('--band-fill-strong', hexToAlpha(iv.color, 0.34));
      band.style.setProperty('--band-fill', hexToAlpha(iv.color, 0.15));
      band.setAttribute('role', 'button');
      band.tabIndex = 0;
      band.setAttribute('aria-label',
        `${track.name}区间${iv.name}，[${iv.start}, ${iv.end})，点击选中`);
      band.innerHTML = `
        <span class="band__tail" data-testid="band-tail" data-interval-id="${iv.id}"></span>
        <span class="band__title">${iv.name}</span>
        <span class="band__range">[${iv.start}, ${iv.end})</span>
      `;
      band.addEventListener('click', (e) => {
        e.stopPropagation();
        selectInterval(track.id, iv.id);
      });
      band.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault(); e.stopPropagation();
          selectInterval(track.id, iv.id);
        }
      });
      lane.appendChild(band);
    }

    bindScrubSurface(lane, () => track.id, { ignoreBand: true });
    dom.lanes.appendChild(lane);

    const view = {
      track, laneEl: lane, canvas, pendingEl: pending,
      segments: new Map(), arrived: 0, transport: null,
      resizeObserver: null,
    };
    trackViews.set(track.id, view);

    // 画布尺寸随保留盒变化（dpr 适配），重绘已到达的包
    if ('ResizeObserver' in window) {
      view.resizeObserver = new ResizeObserver(() => scheduleDraw(track.id));
      view.resizeObserver.observe(canvas);
    }
  }
}

/* ---------------- 点击/拖拽 scrub ---------------- */
function bindScrubSurface(el, trackIdGetter, options = {}) {
  let dragging = false;
  const scrubToEvent = (e) => {
    const rect = el.getBoundingClientRect();
    const clientX = e.clientX ?? (e.touches && e.touches[0]?.clientX);
    if (clientX == null) return;
    const x = clientX - rect.left;
    const t = xToTime(x, pps, duration);
    const trackId = trackIdGetter();
    seek(t, trackId);
  };
  el.addEventListener('pointerdown', (e) => {
    if (options.ignoreBand && e.target.closest('.band')) return;
    if (e.button !== undefined && e.button !== 0) return;
    dragging = true;
    el.setPointerCapture?.(e.pointerId);
    scrubToEvent(e);
  });
  el.addEventListener('pointermove', (e) => { if (dragging) scrubToEvent(e); });
  const end = () => { dragging = false; };
  el.addEventListener('pointerup', end);
  el.addEventListener('pointercancel', end);
}

/* ---------------- 波形绘制 ---------------- */
let drawQueued = new Set();
function scheduleDraw(trackId) {
  if (drawQueued.has(trackId)) return;
  drawQueued.add(trackId);
  requestAnimationFrame(() => {
    drawQueued.delete(trackId);
    drawTrackWaveform(trackId);
  });
}

function sizeCanvas(canvas) {
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = canvas.clientWidth;
  const h = canvas.clientHeight;
  if (w <= 0 || h <= 0) return null;
  const bw = Math.round(w * dpr);
  const bh = Math.round(h * dpr);
  if (canvas.width !== bw || canvas.height !== bh) {
    canvas.width = bw;
    canvas.height = bh;
  }
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { ctx, w, h };
}

function clearTrackCanvas(trackId) {
  const view = trackViews.get(trackId);
  const sized = sizeCanvas(view.canvas);
  if (!sized) return;
  const { ctx, w, h } = sized;
  ctx.clearRect(0, 0, w, h);
}

function drawTrackWaveform(trackId) {
  const view = trackViews.get(trackId);
  if (!view) return;
  const sized = sizeCanvas(view.canvas);
  if (!sized) return;
  const { ctx, w, h } = sized;
  ctx.clearRect(0, 0, w, h);

  // 中线
  ctx.strokeStyle = 'rgba(232,237,255,0.18)';
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(0, Math.round(h / 2) + 0.5);
  ctx.lineTo(w, Math.round(h / 2) + 0.5);
  ctx.stroke();

  for (const packet of view.segments.values()) {
    const iv = view.track.intervals.find((x) => x.id === packet.intervalId);
    const color = iv?.color ?? '#8ab4ff';
    const x0 = timeToX(packet.start, pps);
    const x1 = timeToX(packet.end, pps);
    const amp = h * 0.36;
    const samples = packet.samples;
    ctx.beginPath();
    for (let i = 0; i < samples.length; i += 1) {
      const x = x0 + ((x1 - x0) * i) / (samples.length - 1);
      const y = h / 2 - samples[i] * amp;
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    }
    ctx.strokeStyle = color;
    ctx.globalAlpha = 0.95;
    ctx.lineWidth = 1.6;
    ctx.lineJoin = 'round';
    ctx.stroke();

    // 镜像淡填充，增强波形感
    ctx.beginPath();
    ctx.moveTo(x0, h / 2);
    for (let i = 0; i < samples.length; i += 1) {
      const x = x0 + ((x1 - x0) * i) / (samples.length - 1);
      ctx.lineTo(x, h / 2 + samples[i] * amp * 0.9);
    }
    ctx.lineTo(x1, h / 2);
    ctx.closePath();
    ctx.fillStyle = hexToAlpha(color, 0.16);
    ctx.fill();
    ctx.globalAlpha = 1;
  }
}

/* ---------------- 波形包到达模拟 ---------------- */
function setWaveStatus(trackId, arrived, total, state) {
  dom.waveCount[trackId].textContent = `${arrived}/${total}`;
  dom.waveCount[trackId].dataset.count = String(arrived);
  dom.waveDot[trackId].className = `chip__dot ${state === 'done' ? 'is-done' : 'is-loading'}`;
  dom.waveStatus[trackId].dataset.state = state;
  const view = trackViews.get(trackId);
  if (view?.pendingEl) {
    view.pendingEl.textContent = state === 'done'
      ? `波形包已到齐 ${total}/${total}`
      : `波形包待到达 ${arrived}/${total}`;
    view.pendingEl.style.opacity = state === 'done' ? '0.55' : '1';
  }
}

function replayWaveforms() {
  for (const view of trackViews.values()) view.transport?.cancel();
  clsWindow = 0;
  settledAtMs = null;
  if (firstPacketAtMs != null) firstPacketAtMs = null;

  const allSettled = input.tracks.map((track) => new Promise((resolve) => {
    const view = trackViews.get(track.id);
    view.segments.clear();
    view.arrived = 0;
    clearTrackCanvas(track.id);
    setWaveStatus(track.id, 0, track.intervals.length, 'loading');
    if (layoutMode === 'legacy-flow') view.canvas.style.height = '0px';

    const packets = buildWaveformPackets(track);
    view.transport = schedulePackets(packets, {
      onPacket: (packet, arrived, total) => {
        if (firstPacketAtMs == null) firstPacketAtMs = performance.now() - INIT_TS;
        view.segments.set(packet.intervalId, packet);
        view.arrived = arrived;
        // 旧缺陷对照：首个波形包到达后，画布以自然高度进入文档流，撑高泳道
        if (layoutMode === 'legacy-flow' && arrived === 1) {
          view.canvas.style.height = `${track.legacyWaveHeight}px`;
        }
        drawTrackWaveform(track.id);
        setWaveStatus(track.id, arrived, total, arrived === total ? 'done' : 'loading');
        updateGeometryChip();
        emit('waveform-packet', { trackId: track.id, intervalId: packet.intervalId, arrived, total });
      },
      onSettled: () => {
        setWaveStatus(track.id, track.intervals.length, track.intervals.length, 'done');
        drawTrackWaveform(track.id);
        updateGeometryChip();
        emit('waveform-settled', { trackId: track.id });
        resolve();
      },
    });
  }));

  settledPromise = Promise.all(allSettled).then(() => {
    settledAtMs = performance.now() - INIT_TS;
    updateGeometryChip();
    emit('waveforms-all-settled', getTiming());
    return getTiming();
  });
  emit('waveform-replay', { at: performance.now() - INIT_TS });
  return settledPromise;
}
let settledPromise = Promise.resolve();
function whenWaveformsSettled() { return settledPromise; }

/* ---------------- 几何测量（题面 ≤1px 的直接观测） ---------------- */
function rectInfo(el) {
  if (!el) return null;
  const r = el.getBoundingClientRect();
  return { top: r.top, bottom: r.bottom, left: r.left, right: r.right, width: r.width, height: r.height };
}

function measureGeometry() {
  const laneA = trackViews.get('A')?.laneEl;
  const laneB = trackViews.get('B')?.laneEl;
  const bandBLast = document.getElementById('band-B-i3');
  return {
    measuredAt: performance.now(),
    viewportScrollY: window.scrollY,
    inner: rectInfo(dom.timelineInner),
    ruler: rectInfo(dom.ruler),
    playheadAnchor: rectInfo(dom.playheadKnob),
    playheadAnchorTop: dom.playheadKnob.getBoundingClientRect().top,
    playheadLine: rectInfo(dom.playhead),
    playheadHead: rectInfo(dom.playheadHead),
    trackA: rectInfo(laneA),
    trackB: rectInfo(laneB),
    trackAHeight: laneA ? laneA.getBoundingClientRect().height : null,
    trackBHeight: laneB ? laneB.getBoundingClientRect().height : null,
    bandALast: rectInfo(document.getElementById('band-A-i3')),
    bandBLast: rectInfo(bandBLast),
    bandBTail: rectInfo(document.querySelector('#band-B-i3 .band__tail')),
  };
}

let geometryBaseline = null;
function captureGeometryBaseline() {
  // 强制同步布局后取首帧基线（此时所有静音带已在 DOM 中，波形包尚未到达）
  void dom.playheadKnob.getBoundingClientRect();
  geometryBaseline = measureGeometry();
  updateGeometryChip();
  return geometryBaseline;
}

function updateGeometryChip() {
  const m = measureGeometry();
  dom.playheadY.textContent = String(round2(m.playheadAnchorTop));
  dom.playheadY.dataset.y = String(round2(m.playheadAnchorTop));
  if (!geometryBaseline) return;
  const delta = m.playheadAnchorTop - geometryBaseline.playheadAnchorTop;
  const d = round2(delta);
  dom.geometryDelta.textContent = `${d > 0 ? '+' : ''}${d}px`;
  dom.geometryDelta.dataset.deltaY = String(d);
  const pass = Math.abs(d) <= 1;
  dom.geometryDelta.dataset.pass = String(pass);
  dom.geometryChip.classList.toggle('chip--ok', pass);
  dom.geometryChip.classList.toggle('chip--warn', !pass);
}

/* ---------------- 渲染：活动轨检视面板 ---------------- */
function renderIntervalList() {
  const view = store.activeView();
  const { track, state } = view;
  dom.intervalList.innerHTML = '';
  for (const iv of track.intervals) {
    const li = document.createElement('li');
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'interval-item';
    btn.dataset.intervalId = iv.id;
    btn.dataset.trackId = track.id;
    btn.innerHTML = `
      <span class="interval-item__swatch" style="background:${iv.color}"></span>
      <span>
        <span class="interval-item__name">${iv.name}</span><br>
        <span class="interval-item__range">[${iv.start}, ${iv.end}) · ${iv.id}</span>
      </span>
      <span class="interval-item__state"></span>
    `;
    btn.addEventListener('click', () => selectInterval(track.id, iv.id));
    li.appendChild(btn);
    dom.intervalList.appendChild(li);
  }
  updateIntervalStates();
}

function updateIntervalStates() {
  const view = store.activeView();
  const t = view.state.time;
  for (const btn of dom.intervalList.querySelectorAll('.interval-item')) {
    const iv = view.track.intervals.find((x) => x.id === btn.dataset.intervalId);
    if (!iv) continue;
    const active = iv.start <= t && t < iv.end;
    const stateEl = btn.querySelector('.interval-item__state');
    stateEl.textContent = active ? '当刻有效' : '当刻无效';
    stateEl.className = `interval-item__state ${active ? 'is-active' : 'is-inactive'}`;
    btn.classList.toggle('is-selected', view.state.selectedIntervalId === iv.id);
    btn.setAttribute('aria-pressed', String(view.state.selectedIntervalId === iv.id));
  }
}

function renderSelectionCard() {
  const view = store.activeView();
  const sel = view.selected;
  if (sel) {
    dom.selectionReadout.dataset.selectedInterval = sel.id;
    dom.selectionReadout.innerHTML =
      `已选中 <strong>${view.track.name} · ${sel.name}</strong>（${sel.id}）` +
      `位置 [${sel.start}, ${sel.end}) 秒，长度 ${sel.end - sel.start}s`;
  } else {
    dom.selectionReadout.dataset.selectedInterval = '';
    dom.selectionReadout.textContent = '未选中区间 —— 点击时间轴上的静音带，或下方清单选择。';
  }
  // 时间轴静音带选中态（两轨都要同步，因为清单只显示活动轨）
  for (const band of dom.lanes.querySelectorAll('.band')) {
    const trackId = band.dataset.trackId;
    const sid = store.getState(trackId).selectedIntervalId;
    band.classList.toggle('is-selected', band.dataset.intervalId === sid);
  }
}

function renderTabsAndGutter() {
  const activeId = store.activeTrackId;
  for (const id of TRACK_IDS) {
    const tab = $(`tab-${id}`);
    const active = id === activeId;
    tab.classList.toggle('is-active', active);
    tab.setAttribute('aria-selected', String(active));
    const cell = dom.gutter.querySelector(`.gutter__track[data-track-id="${id}"]`);
    cell?.classList.toggle('is-active', active);
    const lane = trackViews.get(id)?.laneEl;
    lane?.classList.toggle('lane--active', active);
    const chip = dom.gutter.querySelector(`[data-gutter-coverage="${id}"]`);
    if (chip) {
      const c = store.coverageForTrack(id);
      chip.textContent = `覆盖 ${c}`;
      chip.dataset.coverage = String(c);
    }
  }
}

function updateCoverageReadout() {
  const view = store.activeView();
  dom.coverageLabel.textContent = `${view.track.name} · 时刻 ${formatTime(view.state.time)}s`;
  dom.coverageReadout.textContent = String(view.coverage);
  dom.coverageReadout.dataset.coverage = String(view.coverage);
  dom.coverageCard.dataset.coverageWarn = String(view.coverage === 0);
  // 边界跳转按钮当前态
  for (const btn of document.querySelectorAll('.boundary-jumps [data-time]')) {
    const bt = Number(btn.dataset.time);
    btn.classList.toggle('is-current', Math.abs(bt - view.state.time) < 1e-9);
  }
}

function renderPlayhead() {
  const t = store.getState().time;
  const x = timeToX(t, pps);
  dom.playhead.style.left = `${x}px`;
  dom.playheadHead.style.left = `${x}px`;
  dom.playheadKnob.style.left = `${x}px`;
  dom.playhead.dataset.time = String(t);
  dom.timeScrub.value = String(t);
  dom.timeReadout.textContent = `${formatTime(t)} s`;
  dom.timeReadout.dataset.time = String(t);
  updateCoverageReadout();
  updateIntervalStates();
}

function renderAll() {
  renderTabsAndGutter();
  renderIntervalList();
  renderSelectionCard();
  renderPlayhead();
  updateGeometryChip();
}

/* ---------------- 对外操作（同时供 UI 与 DTE API） ---------------- */
function selectTrack(trackId) {
  if (trackId === store.activeTrackId) return store.getSnapshot();
  pausePlayback();
  store.selectTrack(trackId); // 恢复该轨记忆时刻与选中区间
  renderTabsAndGutter();
  renderIntervalList();
  renderSelectionCard();
  renderPlayhead();
  emit('track-change', { trackId, state: store.getState(trackId) });
  return store.getSnapshot();
}

function seek(t, trackId = store.activeTrackId) {
  store.setTime(t, trackId);
  if (trackId === store.activeTrackId) {
    renderPlayhead();
  } else {
    renderTabsAndGutter(); // 更新非活动轨 gutter 覆盖数
  }
  emit('time-change', { trackId, time: store.getState(trackId).time });
}

function selectInterval(trackId, intervalId) {
  if (trackId !== store.activeTrackId) {
    store.selectTrack(trackId);
  }
  store.selectInterval(trackId, intervalId);
  renderTabsAndGutter();
  renderIntervalList();
  renderSelectionCard();
  renderPlayhead();
  emit('selection-change', { trackId, intervalId });
}

function playPlayback() {
  if (playing) return;
  if (store.getState().time >= duration) store.setTime(0);
  playing = true;
  playLastTs = performance.now();
  dom.btnPlay.setAttribute('aria-pressed', 'true');
  dom.btnPlay.textContent = '⏸ 暂停';
  emit('play');
}
function pausePlayback() {
  if (!playing) return;
  playing = false;
  dom.btnPlay.setAttribute('aria-pressed', 'false');
  dom.btnPlay.textContent = '▶ 播放';
  emit('pause');
}
function togglePlayback() { playing ? pausePlayback() : playPlayback(); }

function setLayoutMode(mode, opts = {}) {
  if (mode !== 'reserved' && mode !== 'legacy-flow') throw new Error(`未知布局模式: ${mode}`);
  layoutMode = mode;
  dom.timeline.dataset.layout = mode;
  dom.layoutMode.value = mode;
  for (const view of trackViews.values()) {
    if (mode === 'reserved') {
      // 修复模式：内联固定公开高度，波形画布绝对填充，到达前后盒高不变
      view.laneEl.style.height = `${view.track.publicHeight}px`;
      view.canvas.style.height = '';
    } else {
      // 旧缺陷对照：解除内联固定高度，交给 CSS height:auto + min-height:公开高度；
      // 波形画布变为普通流元素，首包到达后以自然高度撑高泳道、下推后续行。
      view.laneEl.style.height = '';
    }
  }
  if (opts.replay !== false) replayWaveforms();
  // 模式切换后重新测量基线（对照模式下基线仍是首帧 reserved 基线，便于看到位移）
  updateGeometryChip();
  emit('layout-mode-change', { mode });
  return mode;
}

function resetAll() {
  pausePlayback();
  store.reset({ initialTrackId: 'A', initialTimes: { A: 4, B: 4 } });
  layoutMode = 'reserved';
  dom.timeline.dataset.layout = 'reserved';
  dom.layoutMode.value = 'reserved';
  for (const view of trackViews.values()) {
    view.laneEl.style.height = `${view.track.publicHeight}px`;
    view.canvas.style.height = '';
  }
  clsTotal = 0;
  clsWindow = 0;
  dom.clsReadout.textContent = '0.000';
  renderAll();
  captureGeometryBaseline();
  return replayWaveforms();
}

function getTiming() {
  return {
    bandsReadyMs: round2(bandsReadyMs),
    firstPacketAtMs: firstPacketAtMs == null ? null : round2(firstPacketAtMs),
    settledAtMs: settledAtMs == null ? null : round2(settledAtMs),
  };
}

/* ---------------- 事件绑定 ---------------- */
dom.btnPlay.addEventListener('click', togglePlayback);
dom.btnRestart.addEventListener('click', () => {
  pausePlayback();
  seek(0);
});
dom.btnReplayWave.addEventListener('click', () => replayWaveforms());
dom.timeScrub.addEventListener('input', (e) => seek(Number(e.target.value)));
document.querySelectorAll('.boundary-jumps [data-time]').forEach((btn) => {
  btn.addEventListener('click', () => seek(Number(btn.dataset.time)));
});
document.querySelectorAll('.track-tab').forEach((tab) => {
  tab.addEventListener('click', () => selectTrack(tab.dataset.track));
});
dom.layoutMode.addEventListener('change', (e) => setLayoutMode(e.target.value));
document.addEventListener('keydown', (e) => {
  if (e.code !== 'Space') return;
  const tag = (e.target.tagName || '').toLowerCase();
  if (tag === 'input' || tag === 'button' || tag === 'select' || e.target.isContentEditable) return;
  e.preventDefault();
  togglePlayback();
});

// 视口尺寸变化时重绘画布（RO 也会处理，这里兜底）
window.addEventListener('resize', () => {
  for (const id of TRACK_IDS) scheduleDraw(id);
  updateGeometryChip();
});

/* ---------------- 启动渲染 ---------------- */
buildRuler();
buildTracks();
bandsReadyMs = performance.now() - INIT_TS;
renderAll();
captureGeometryBaseline();
startFpsLoop();

// 首帧后再校准一次基线（确保浏览器完成首次布局）
requestAnimationFrame(() => {
  captureGeometryBaseline();
  updateGeometryChip();
});

const readyPromise = replayWaveforms();

/* ---------------- 公开 API（测试与核验驱动） ---------------- */
const DTE = {
  version: '1.0.0',
  input,
  pps,
  duration,
  model: { coverageAt, activeIntervals, boundaryAt, formatTime, timeToX, xToTime, isYStable },
  on(event, fn) {
    if (!emitter.has(event)) emitter.set(event, new Set());
    emitter.get(event).add(fn);
    return () => emitter.get(event)?.delete(fn);
  },
  emit,
  // 状态
  getState: () => store.getSnapshot(),
  activeView: () => store.activeView(),
  getActiveTrackId: () => store.activeTrackId,
  getTrackPublicHeight: (trackId) => trackById(trackId)?.publicHeight ?? null,
  getCoverage: (trackId, t) => {
    const track = trackById(trackId);
    return track ? coverageAt(track.intervals, t) : null;
  },
  boundaryAt: (trackId, t) => boundaryAt(trackById(trackId).intervals, t),
  // 操作
  selectTrack,
  setTime: (t, trackId) => seek(t, trackId ?? store.activeTrackId),
  seek,
  selectInterval,
  play: playPlayback,
  pause: pausePlayback,
  togglePlay: togglePlayback,
  isPlaying: () => playing,
  reset: resetAll,
  // 波形
  replayWaveforms,
  whenWaveformsSettled,
  getWaveState: (trackId) => {
    const v = trackViews.get(trackId);
    return v ? { arrived: v.arrived, total: v.track.intervals.length, segments: [...v.segments.keys()] } : null;
  },
  // 布局/几何
  setLayoutMode,
  getLayoutMode: () => layoutMode,
  measureGeometry,
  getNextRowPlayheadY: () => measureGeometry().playheadAnchorTop,
  getLayoutShifts: () => ({ total: round2(clsTotal), window: round2(clsWindow) }),
  // 性能/时序
  getPerfStats,
  sampleFps,
  getTiming,
  wait: (ms) => new Promise((r) => setTimeout(r, ms)),
  ready: readyPromise,
};

window.DTE = DTE;
window.__DTE_READY__ = true;
window.dispatchEvent(new CustomEvent('dte:ready', { detail: DTE }));

// 控制台给人工核验者的提示
// eslint-disable-next-line no-console
console.info('[双轨剪辑页] DTE 已就绪：window.DTE；测试入口 tests/browser-tests.html');
