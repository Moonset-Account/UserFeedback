/**
 * 演示页接线：宿主页外框 → 面板帧末结算 → 回执账本 → 原样显示。
 *
 * 宿主页只做两件事：
 *   1) 决定外框尺寸并推给面板；
 *   2) 原样显示账本「已应用」的那份回执（版别与内容宽高）。
 * 它绝不根据回执去改外框，因此不会形成切换回路。
 *
 * 切换到「旧版」时，宿主页故意退化为「收到什么就显示什么」，
 * 用来直观复现同一外框上紧凑/宽版交替的现象。
 */

import { PanelEngine } from './../shared/panel-engine.js';
import { ReceiptLedger } from './../shared/receipt-ledger.js';
import { PanelRuntime } from './panel-runtime.js';
import { computeLayout } from './../shared/sizing.js';

const $ = (id) => document.getElementById(id);

const els = {
  panel: $('panel'),
  panelContent: $('panelContent'),
  panelMeta: $('panelMeta'),
  panelTitle: $('panelTitle'),
  threshold: $('thresholdLine'),
  ruler: $('ruler'),
  rulerLabel: $('rulerLabel'),
  hostTierTag: $('hostTierTag'),
  hostSizes: $('hostSizes'),
  hostSeq: $('hostSeq'),
  widthRange: $('widthRange'),
  heightRange: $('heightRange'),
  widthOut: $('widthOut'),
  heightOut: $('heightOut'),
  modeSelect: $('modeSelect'),
  stats: $('stats'),
  reasonGrid: $('reasonGrid'),
  receiptList: $('receiptList'),
  showLegacyStale: $('showLegacyStale'),
};

const state = {
  frame: { w: 192, h: 60 },
  delayed: false,
  received: [],
  legacyTimers: [],
  naive: null,
  naiveFlips: 0,
};

const ledger = new ReceiptLedger();

function deliver(receipt) {
  const result = ledger.receive(receipt, { ...state.frame }, performance.now());
  state.received.push({ receipt, result });

  // 旧宿主：不校验、直接显示收到的回执，仅用于对照复现交替。
  if (runtime.mode === 'legacy') {
    if (state.naive && state.naive.tier !== receipt.tier) state.naiveFlips += 1;
    state.naive = receipt;
  }

  render();
  return result;
}

const runtime = new PanelRuntime({
  panelEl: els.panel,
  contentEl: els.panelContent,
  send: (receipt) => {
    if (state.delayed) setTimeout(() => deliver(receipt), 180);
    else deliver(receipt);
  },
});

function tagText(tier) {
  return tier === 'wide' ? '宽版' : '紧凑版';
}

function picked() {
  return runtime.mode === 'legacy' && state.naive ? state.naive : ledger.lastApplied?.receipt ?? null;
}

function render() {
  const shown = picked();

  if (shown) {
    const { tier, outerW, outerH, contentW, contentH, seq } = shown;
    els.panel.dataset.tier = tier;
    els.panelMeta.textContent = '';
    els.panelTitle.textContent = `${tagText(tier)} ${contentW}×${contentH}`;
    els.hostTierTag.textContent = tagText(tier);
    els.hostTierTag.className = `tag tag-${tier}`;
    els.hostSizes.textContent = `内容 ${contentW}×${contentH} · 外框 ${outerW}×${outerH}`;
    els.hostSeq.textContent = `#${seq}`;
  } else {
    els.hostTierTag.textContent = '等待回执';
    els.hostTierTag.className = 'tag';
    els.hostSizes.textContent = '—';
    els.hostSeq.textContent = '';
  }

  const expected = computeLayout(state.frame.w, state.frame.h);
  const rows = [
    ['当前外框', `${state.frame.w}×${state.frame.h}`],
    ['应收版别', tagText(expected.tier)],
    ['已应用', ledger.appliedCount],
    ['收到', ledger.receivedCount],
    ['拒绝', ledger.rejectedCount],
    ['面板发出', runtime.emissions],
  ];
  if (runtime.mode === 'legacy') rows.push(['旧宿主切换次数', state.naiveFlips]);

  els.stats.innerHTML = rows
    .map(([k, v]) => `<span class="k">${k}</span><span class="v">${v}</span>`)
    .join('');

  const reasons = [
    ['旧帧（外框已变）', 'stale-frame'],
    ['版别不自洽', 'inconsistent'],
    ['同一帧重复', 'duplicate'],
    ['序号倒流', 'stale-seq'],
    ['结构畸形', 'malformed'],
  ];
  els.reasonGrid.innerHTML = reasons
    .map(([label, key]) => {
      const n = ledger.reasons[key] || 0;
      return `<span class="k">${label}</span><span class="v${n ? '' : ' zero'}">${n}</span>`;
    })
    .join('');

  const items = state.received.slice(-24).reverse();
  els.receiptList.innerHTML = items
    .map(({ receipt, result }) => {
      const ok = result.status === 'applied';
      const badge = ok
        ? '<span class="badge badge-applied">采用</span>'
        : `<span class="badge badge-rejected">${result.reason}</span>`;
      const legacy = receipt.legacy ? ' · 旧模板' : '';
      return `<li>${badge}<span class="detail">外框 ${receipt.outerW}×${receipt.outerH} · ${tagText(receipt.tier)} · 内容 ${receipt.contentW}×${receipt.contentH} · #${receipt.seq}${legacy}</span></li>`;
    })
    .join('');
}

function syncInputs() {
  els.widthRange.value = String(state.frame.w);
  els.heightRange.value = String(state.frame.h);
  els.widthOut.textContent = String(state.frame.w);
  els.heightOut.textContent = String(state.frame.h);
}

function clearLegacyTimers() {
  for (const id of state.legacyTimers) cancelAnimationFrame(id);
  state.legacyTimers = [];
}

/** 旧版复现：外框每次变化后连续数帧重新评估，暴露交替。 */
function driveLegacy(w, h, frames = 6) {
  clearLegacyTimers();
  if (runtime.mode !== 'legacy') return;
  const step = (n) => {
    if (n <= 0 || runtime.mode !== 'legacy') return;
    runtime.setFrame(w, h);
    state.legacyTimers.push(requestAnimationFrame(() => step(n - 1)));
  };
  step(frames);
}

function applyFrame(w, h, { legacyDrive = true } = {}) {
  state.frame = { w: Math.max(0, Math.round(w)), h: Math.max(0, Math.round(h)) };
  runtime.setFrame(state.frame.w, state.frame.h);
  syncInputs();
  render();
  if (runtime.mode === 'legacy' && legacyDrive) driveLegacy(state.frame.w, state.frame.h);
}

function setMode(mode) {
  clearLegacyTimers();
  runtime.setMode(mode);
  state.naive = null;
  state.naiveFlips = 0;
  els.panel.dataset.tier = 'compact';
  render();
  if (mode === 'legacy') driveLegacy(state.frame.w, state.frame.h);
  else runtime.setFrame(state.frame.w, state.frame.h);
}

function resetAll() {
  clearLegacyTimers();
  ledger.reset();
  state.frame = { w: 192, h: 60 };
  state.naive = null;
  state.naiveFlips = 0;
  state.received = [];
  state.delayed = false;
  els.showLegacyStale.checked = false;
  els.modeSelect.value = 'fixed';
  runtime.setMode('fixed');
  runtime.engine = new PanelEngine();
  runtime.seq = 0;
  runtime.applyPadding(8);
  runtime.tier = 'compact';
  els.panel.dataset.tier = 'compact';
  applyFrame(192, 60, { legacyDrive: false });
  syncInputs();
  render();
}

function oneFrameJump() {
  // 宿主页在同一帧内连发两个外框；修复版只认最后那个，旧版两次都回执。
  runtime.setFrame(192, 60);
  runtime.setFrame(216, 60);
  state.frame = { w: 216, h: 60 };
  syncInputs();
  render();
  if (runtime.mode === 'legacy') driveLegacy(216, 60);
}

/* ---------- 绑定控件 ---------- */

els.widthRange.addEventListener('input', () => applyFrame(Number(els.widthRange.value), state.frame.h));
els.heightRange.addEventListener('input', () => applyFrame(state.frame.w, Number(els.heightRange.value)));
els.modeSelect.addEventListener('change', () => setMode(els.modeSelect.value));

document.querySelectorAll('button[data-w]').forEach((btn) => {
  btn.addEventListener('click', () => applyFrame(Number(btn.dataset.w), Number(btn.dataset.h)));
});

els.showLegacyStale.addEventListener('change', () => {
  state.delayed = els.showLegacyStale.checked;
});

$('frameJumpBtn').addEventListener('click', oneFrameJump);

$('heightBumpBtn').addEventListener('click', () => {
  applyFrame(state.frame.w, state.frame.h === 70 ? 60 : 70);
});

$('lateReceiptBtn').addEventListener('click', () => {
  // 1) 旧帧回执（192×60），序号比当前还新 —— 只能靠外框比对拦下。
  const stale = runtime.engine.makeStaleReceipt(192, 60);
  deliver(stale);
  // 2) 旧模板腔调的回执：216 外框却报紧凑版、内容 200 —— 结构自洽校验拦下。
  runtime.engine.seq += 1;
  deliver({
    type: 'panel-receipt',
    seq: runtime.engine.seq,
    outerW: 216,
    outerH: 60,
    tier: 'compact',
    padding: 8,
    contentW: 200,
    contentH: 44,
    emittedAt: performance.now(),
    legacy: true,
  });
});

$('resetBtn').addEventListener('click', resetAll);

/* ---------- 自检入口（供 browser-check 使用） ---------- */

function settle(ms = 260) {
  return new Promise((resolve) => {
    let frames = 0;
    const step = () => {
      frames += 1;
      if (frames >= 4) setTimeout(resolve, ms);
      else requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  });
}

function snapshot() {
  const applied = ledger.lastApplied;
  const shown = picked();
  return {
    frame: { ...state.frame },
    mode: runtime.mode,
    emissions: runtime.emissions,
    runtimeTier: runtime.tier,
    runtimePadding: runtime.padding,
    panelTier: els.panel.dataset.tier,
    panelPadding: els.panel.style.padding,
    appliedCount: ledger.appliedCount,
    receivedCount: ledger.receivedCount,
    rejectedCount: ledger.rejectedCount,
    reasons: { ...ledger.reasons },
    naiveFlips: state.naiveFlips,
    shown: shown
      ? {
          seq: shown.seq,
          outerW: shown.outerW,
          outerH: shown.outerH,
          tier: shown.tier,
          padding: shown.padding,
          contentW: shown.contentW,
          contentH: shown.contentH,
        }
      : null,
    applied: applied
      ? {
          seq: applied.receipt.seq,
          outerW: applied.receipt.outerW,
          outerH: applied.receipt.outerH,
          tier: applied.receipt.tier,
          padding: applied.receipt.padding,
          contentW: applied.receipt.contentW,
          contentH: applied.receipt.contentH,
        }
      : null,
    appliedHistory: ledger.appliedHistory.map((a) => ({
      seq: a.receipt.seq,
      outerW: a.receipt.outerW,
      outerH: a.receipt.outerH,
      tier: a.receipt.tier,
      contentW: a.receipt.contentW,
      contentH: a.receipt.contentH,
    })),
    hostReadout: {
      tier: els.hostTierTag.textContent,
      sizes: els.hostSizes.textContent,
    },
    measured: (() => {
      const r = els.panelContent.getBoundingClientRect();
      return { w: Math.round(r.width), h: Math.round(r.height) };
    })(),
  };
}

window.__panelDemo = {
  settle,
  snapshot,
  reset: resetAll,
  setMode,
  setFrame: (w, h) => applyFrame(w, h, { legacyDrive: false }),
  oneFrameJump,
  injectLate: () => $('lateReceiptBtn').click(),
  heightBump: () => $('heightBumpBtn').click(),
  enableDelayed: (on) => {
    state.delayed = !!on;
    els.showLegacyStale.checked = !!on;
  },
  ledger,
  runtime,
};

/* ---------- 阈值标尺 ---------- */

/**
 * 外框从舞台左侧 60px 处起算（不影响外框自身的坐标，只是让面板不贴边）。
 * 竖线画在「舞台内边距 18px + 60px + 200px」处，直观标出 200px 分界。
 */
function placeThreshold() {
  const panelOrigin = 18 + 60; // 舞台内边距 + 宿主区左侧留白
  els.ruler.style.marginLeft = '60px';
  els.rulerLabel.style.left = '200px'; // 相对标尺起点，即面板外框 200px 处
  els.threshold.style.left = `${panelOrigin + 200}px`;
}

/* ---------- 错误采集（核验用；不吞掉真实异常） ---------- */

window.__panelErrors = [];
window.addEventListener('error', (ev) => {
  window.__panelErrors.push(String(ev.message || ev.error || 'error'));
});
window.addEventListener('unhandledrejection', (ev) => {
  window.__panelErrors.push(String(ev.reason || 'unhandledrejection'));
});

placeThreshold();
runtime.setFrame(state.frame.w, state.frame.h); // 首屏即按 192×60 选版
syncInputs();
render();
window.__panelDemoReady = true;
