import {
  MeterStore,
} from './store.js';
import { encodeFrame, decodePacket, utf8ByteLength, MAX_PACKET_BYTES } from './protocol.js';
import { makeFrame, createRng } from './generator.js';

const $ = (id) => document.getElementById(id);

const els = {
  canvas: $('level-canvas'),
  lastPacket: $('last-packet'),
  bytes: $('bytes'),
  seq: $('seq'),
  leftStat: $('left-stat'),
  rightStat: $('right-stat'),
  leftPeak: $('left-peak'),
  rightPeak: $('right-peak'),
  pending: $('pending'),
  dropped: $('dropped'),
  status: $('status'),
  pauseBtn: $('pause'),
  stepBtn: $('step'),
  spikeBtn: $('spike'),
  resumeBtn: $('resume'),
  collapseBtn: $('collapse'),
  collapseBody: $('collapse-body'),
  collapseLeft: $('collapse-left'),
  collapseRight: $('collapse-right'),
  collapseSeq: $('collapse-seq'),
  frameLog: $('frame-log'),
  autoBtn: $('auto'),
};

const store = new MeterStore();
const rng = createRng(0x5eed);
let nextSeq = 1;
let autoTimer = null;
const ctx = els.canvas.getContext('2d');

function pushFrame({ spike = false, complete = true } = {}) {
  const frame = makeFrame({ seq: nextSeq, rng, spike });
  nextSeq += 1;
  if (!complete) {
    // Simulate a truncated burst: one column arrives short of the 17..37
    // contract. Such a frame must never paint.
    frame.right = frame.right.slice(0, 8);
  }
  const accepted = store.receive(frame);
  logFrame(frame, accepted);
  return { frame, accepted };
}

function logFrame(frame, accepted) {
  const row = document.createElement('li');
  row.className = accepted ? 'ok' : 'rejected';
  const leftLen = frame.left.length;
  const rightLen = frame.right.length;
  row.textContent = accepted
    ? `seq ${frame.seq} · L ${leftLen} samp → min ${accepted.left.min} / max ${accepted.left.max} / last ${accepted.left.last} · R ${rightLen} samp → min ${accepted.right.min} / max ${accepted.right.max} / last ${accepted.right.last}`
    : `seq ${frame.seq} · L ${leftLen} / R ${rightLen} samp → rejected (incomplete)`;
  els.frameLog.prepend(row);
  while (els.frameLog.children.length > 8) els.frameLog.lastElementChild.remove();
}

function fmt(value) {
  return String(value);
}

function draw(summary) {
  const { width, height } = els.canvas;
  ctx.clearRect(0, 0, width, height);

  const laneH = height / 2;
  const drawLane = (y0, stats, chooseColor) => {
    const padX = 24;
    const plotW = width - padX * 2;
    const midY = y0 + laneH / 2;
    const amplitude = (laneH / 2) * 0.78;

    ctx.strokeStyle = '#2a3140';
    ctx.beginPath();
    ctx.moveTo(padX, midY);
    ctx.lineTo(padX + plotW, midY);
    ctx.stroke();

    if (!stats) return;

    const span = Math.max(1, stats.max - stats.min);
    const toY = (v) => midY - (v / span) * amplitude;
    const xOf = (frac) => padX + plotW * frac;

    // Band: min..max as a filled region.
    const yMax = toY(stats.max);
    const yMin = toY(stats.min);
    ctx.fillStyle = chooseColor(0.16);
    ctx.fillRect(padX, Math.min(yMax, yMin), plotW, Math.abs(yMin - yMax) || 1);

    ctx.strokeStyle = chooseColor(0.9);
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(xOf(0), yMax);
    ctx.lineTo(xOf(0.7), yMax);
    ctx.stroke();

    // Last sample marker.
    const yLast = toY(stats.last);
    ctx.fillStyle = chooseColor(1);
    ctx.beginPath();
    ctx.arc(xOf(0.92), yLast, 4, 0, Math.PI * 2);
    ctx.fill();

    ctx.fillStyle = '#8b94a7';
    ctx.font = '12px ui-monospace, monospace';
    ctx.fillText(`min ${fmt(stats.min)}`, xOf(0.0) + 4, y0 + 16);
    ctx.fillText(`max ${fmt(stats.max)}`, xOf(0.4) + 4, y0 + 16);
    ctx.fillText(`last ${fmt(stats.last)}`, xOf(0.75) + 4, y0 + 16);
  };

  drawLane(0, summary && summary.left, (a) => `rgba(90, 170, 255, ${a})`);
  drawLane(laneH, summary && summary.right, (a) => `rgba(255, 140, 90, ${a})`);

  ctx.strokeStyle = '#202634';
  ctx.beginPath();
  ctx.moveTo(0, laneH);
  ctx.lineTo(width, laneH);
  ctx.stroke();
}

function render(snap) {
  draw(snap.visible);

  els.bytes.textContent = snap.visible ? `${byteLenOf(snap.visible)} / ${MAX_PACKET_BYTES} B` : '—';
  els.seq.textContent = snap.visible ? `seq ${snap.visible.seq}` : '—';

  if (snap.visible) {
    const packet = encodeFrame(snap.visible.left, snap.visible.right);
    els.lastPacket.textContent = packet;
  } else {
    els.lastPacket.textContent = '—';
  }

  const show = (el, stats) => {
    el.textContent = stats
      ? `min ${fmt(stats.min)} · max ${fmt(stats.max)} · last ${fmt(stats.last)}`
      : 'min — · max — · last —';
  };
  show(els.leftStat, snap.visible && snap.visible.left);
  show(els.rightStat, snap.visible && snap.visible.right);

  els.leftPeak.textContent = snap.newest ? fmt(snap.newest.left.max) : '—';
  els.rightPeak.textContent = snap.newest ? fmt(snap.newest.right.max) : '—';

  els.pending.textContent = String(snap.pendingCount);
  els.dropped.textContent = String(snap.droppedBacklog);
  els.status.textContent = snap.suspended ? 'paused (backlog)' : 'live';

  // Collapsed view keeps the newest frame's peak after reopen.
  if (snap.collapsed) {
    els.collapseLeft.textContent = `L peak ${fmt(snap.collapsed.left.max)}`;
    els.collapseRight.textContent = `R peak ${fmt(snap.collapsed.right.max)}`;
    els.collapseSeq.textContent = `seq ${snap.collapsed.seq}`;
  } else {
    els.collapseLeft.textContent = 'L peak —';
    els.collapseRight.textContent = 'R peak —';
    els.collapseSeq.textContent = '';
  }
}

function byteLenOf(summary) {
  return utf8ByteLength(encodeFrame(summary.left, summary.right));
}

store.subscribe(render);

els.pauseBtn.addEventListener('click', () => {
  store.suspend();
});

els.resumeBtn.addEventListener('click', () => {
  store.resume();
});

els.stepBtn.addEventListener('click', () => {
  pushFrame({ spike: false });
});

els.spikeBtn.addEventListener('click', () => {
  pushFrame({ spike: true });
});

els.autoBtn.addEventListener('click', () => {
  if (autoTimer) {
    clearInterval(autoTimer);
    autoTimer = null;
    els.autoBtn.textContent = 'Auto: off';
    return;
  }
  els.autoBtn.textContent = 'Auto: on';
  autoTimer = setInterval(() => {
    pushFrame({ spike: Math.random() < 0.35 });
  }, 900);
});

els.collapseBtn.addEventListener('click', () => {
  const hidden = els.collapseBody.hasAttribute('hidden');
  if (hidden) els.collapseBody.removeAttribute('hidden');
  else els.collapseBody.setAttribute('hidden', '');
  els.collapseBtn.setAttribute('aria-expanded', String(hidden));
  els.collapseBtn.textContent = hidden ? 'Collapse meter' : 'Expand meter';
});

render(store.snapshot());
// First complete frame on load.
pushFrame({ spike: true });

// Expose a tiny hook for the automated in-browser test harness.
window.__meter = { store, pushFrame, decodePacket, encodeFrame };
