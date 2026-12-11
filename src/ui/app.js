// 试映页 UI 装配：所有渲染都读取控制器的单一状态；播放器与下载共用 viewCues。

import { MANIFEST_URL } from '../core/config.js';
import { createController } from '../core/controller.js';
import {
  createHttpTransport,
  createLatencyTransport,
  createNetworkLog,
  createRecordingTransport
} from '../core/transport.js';
import { activeCuesAt } from '../core/subtitles.js';
import { escapeHtml, renderInlineHtml } from '../core/markup.js';

const params = new URLSearchParams(window.location.search);
const INSTANT = params.has('instant');
const RACE_AUTO = params.get('race') === '1';
const SPEED = Number(params.get('speed') ?? '1') || 1;
const PLAYER_DURATION_MS = 24_000;

// 本地核验用：把未捕获错误打到控制台，CDP 冒烟可直接采集。
window.addEventListener('error', (event) => {
  console.error('[page-error]', event.message, event.filename ? `${event.filename}:${event.lineno}:${event.colno}` : '');
});
window.addEventListener('unhandledrejection', (event) => {
  console.error('[page-unhandledrejection]', event.reason?.stack || event.reason);
});

const $ = (id) => document.getElementById(id);
const els = {
  tabs: $('session-tabs'),
  raceRun: $('race-run'),
  raceResult: $('race-result'),
  verdictStrip: $('verdict-strip'),
  stage: $('stage'),
  seatTag: $('seat-tag'),
  overlay: $('subtitle-overlay'),
  playToggle: $('play-toggle'),
  restart: $('restart'),
  seek: $('seek'),
  timeReadout: $('time-readout'),
  mappingPanel: $('mapping-panel'),
  mappingHint: $('mapping-session-hint'),
  mapStatus: $('map-status'),
  cueList: $('cue-list'),
  cueCountHint: $('cue-count-hint'),
  downloadVtt: $('download-vtt'),
  copyVtt: $('copy-vtt'),
  recheck: $('recheck-consistency'),
  vttPreview: $('vtt-preview'),
  netTbody: $('net-tbody'),
  netSummary: $('net-summary'),
  eventLog: $('event-log'),
  reviewAck: $('review-ack'),
  enterReview: $('enter-review'),
  internalSlot: $('internal-panel-slot'),
  toast: $('toast')
};

let netLog = createNetworkLog();
let netUnsubscribe = netLog.subscribe(() => render());
const rosterCache = new Map();

function buildTransport(log) {
  const http = createHttpTransport();
  const core = INSTANT ? http : createLatencyTransport(http, { speed: SPEED });
  return createRecordingTransport(core, log);
}

let ctrl = createController({ transport: buildTransport(netLog) });
let unbindController = bindController(ctrl);

function bindController(controller) {
  const offState = controller.subscribe(() => render());
  const offEvent = controller.onEvent((event) => {
    if (event.type === 'roster-committed') {
      rosterCache.set(event.sessionId, event.mapping);
      renderTabMaps();
    }
  });
  return () => {
    offState();
    offEvent();
  };
}

let toastTimer = null;
function toast(message, kind = 'info') {
  els.toast.textContent = message;
  els.toast.style.borderColor = kind === 'error' ? 'var(--danger)' : 'var(--accent)';
  els.toast.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => els.toast.classList.remove('show'), 2600);
}

function pad2(n) {
  return String(n).padStart(2, '0');
}
function formatClock(ms) {
  const v = Math.max(0, Math.round(ms));
  const m = Math.floor(v / 60_000);
  const s = Math.floor((v % 60_000) / 1000);
  const tenths = Math.floor((v % 1000) / 100);
  return `${pad2(m)}:${pad2(s)}.${tenths}`;
}
function shortUrl(url) {
  try {
    const u = new URL(url, window.location.origin);
    return u.pathname + (u.search || '');
  } catch {
    return String(url);
  }
}
function aliasBadgeClass(alias) {
  if (alias === '甲') return 'jia';
  if (alias === '乙') return 'yi';
  return 'unknown';
}

// ---------- 播放器虚拟时间轴 ----------
const player = { currentMs: 0, playing: false, raf: 0, lastTs: 0 };

function updateStage() {
  const state = ctrl.getState();
  const active = activeCuesAt(state.viewCues, player.currentMs);
  if (active.length === 0) {
    els.overlay.innerHTML = `<div class="stage-empty">${state.viewCues.length > 0 ? '当前时刻无字幕' : '字幕与名单加载中…'}</div>`;
  } else {
    els.overlay.innerHTML = active
      .map(
        (cue) => `<div class="sub-line"><span class="speaker-badge ${aliasBadgeClass(cue.speakerAlias)}">${escapeHtml(
          cue.speakerAlias
        )}</span>${renderInlineHtml(cue.text)}</div>`
      )
      .join('');
  }
  els.timeReadout.textContent = `${formatClock(player.currentMs)} / ${formatClock(PLAYER_DURATION_MS)}`;
  els.seek.value = String(Math.round(player.currentMs / 50) * 50);
}

function frame(timestamp) {
  if (!player.playing) return;
  if (!player.lastTs) player.lastTs = timestamp;
  const dt = timestamp - player.lastTs;
  player.lastTs = timestamp;
  player.currentMs = Math.min(PLAYER_DURATION_MS, player.currentMs + dt);
  if (player.currentMs >= PLAYER_DURATION_MS) setPlaying(false);
  updateStage();
  player.raf = requestAnimationFrame(frame);
}

function setPlaying(playing) {
  player.playing = playing;
  els.playToggle.textContent = playing ? '⏸ 暂停' : '▶ 播放';
  if (playing) {
    player.lastTs = 0;
    cancelAnimationFrame(player.raf);
    player.raf = requestAnimationFrame(frame);
  } else {
    cancelAnimationFrame(player.raf);
  }
}

els.playToggle.addEventListener('click', () => {
  const state = ctrl.getState();
  if (state.viewCues.length === 0) {
    toast('字幕尚未就绪', 'error');
    return;
  }
  if (player.currentMs >= PLAYER_DURATION_MS) player.currentMs = 0;
  setPlaying(!player.playing);
});
els.restart.addEventListener('click', () => {
  player.currentMs = 0;
  updateStage();
});
els.seek.addEventListener('input', () => {
  player.currentMs = Number(els.seek.value);
  updateStage();
});

// ---------- 场次切换 ----------
els.tabs.addEventListener('click', async (event) => {
  const button = event.target.closest('.session-tab');
  if (!button) return;
  const sessionId = button.dataset.session;
  try {
    await ctrl.switchSession(sessionId);
  } catch (error) {
    toast(`换场失败：${error.message}`, 'error');
  }
});

function renderTabMaps() {
  document.querySelectorAll('.session-tab').forEach((button) => {
    const id = button.dataset.session;
    const mapEl = button.querySelector('.tab-map');
    const mapping = rosterCache.get(id);
    mapEl.textContent = mapping ? mapping : '名单加载中…';
  });
}

// ---------- 下载 / 复制 ----------
function downloadExternal() {
  const exportModel = ctrl.buildExport();
  const blob = new Blob([exportModel.content], { type: exportModel.mime });
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = objectUrl;
  anchor.download = exportModel.filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(objectUrl), 1500);
  toast(`已生成 ${exportModel.filename}（${exportModel.model.cues.length} 条，一致性 ${exportModel.consistency.ok ? '通过' : '失败'}）`);
}

els.downloadVtt.addEventListener('click', () => {
  try {
    downloadExternal();
  } catch (error) {
    toast(error.message, 'error');
  }
});

els.copyVtt.addEventListener('click', async () => {
  try {
    const exportModel = ctrl.buildExport();
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(exportModel.content);
      toast('VTT 已复制到剪贴板');
    } else {
      const area = document.createElement('textarea');
      area.value = exportModel.content;
      document.body.appendChild(area);
      area.select();
      document.execCommand('copy');
      area.remove();
      toast('VTT 已复制');
    }
  } catch (error) {
    toast(`复制失败：${error.message}`, 'error');
  }
});

els.recheck.addEventListener('click', () => {
  ctrl.rebuildView();
  const ok = ctrl.getState().consistency?.ok;
  toast(ok ? '播放模型与下载 VTT 逐字段一致 ✓' : '一致性核验未通过，见控制台', ok ? 'info' : 'error');
});

// ---------- 内审席闸门 ----------
els.reviewAck.addEventListener('change', () => {
  els.enterReview.disabled = !els.reviewAck.checked;
});
els.enterReview.addEventListener('click', async () => {
  els.enterReview.disabled = true;
  els.enterReview.textContent = '加载中…';
  try {
    await ctrl.enterInternalReview();
    toast('已进入内审席：仅本次显式动作加载了内审专用字幕');
  } catch (error) {
    toast(`内审字幕加载失败：${error.message}`, 'error');
  } finally {
    els.enterReview.textContent = '进入内审席并加载当前场次内审字幕';
    els.enterReview.disabled = !els.reviewAck.checked;
  }
});

// ---------- 渲染 ----------
function verdictChip({ id, label, value, tone = '' }) {
  return `<div class="verdict ${tone}" id="verdict-${id}"><span class="dot"></span><div><div class="v-label">${escapeHtml(
    label
  )}</div><div class="v-value">${value}</div></div></div>`;
}

function renderVerdicts(state, counts) {
  const activeLabel = state.manifest?.sessions?.find((s) => s.id === state.activeSessionId)?.label ?? state.activeSessionId ?? '—';
  const viewLabel = state.session?.label ?? state.viewSessionId ?? '—';
  let ownershipTone = '';
  let ownershipValue = '等待启动';
  if (state.activeSessionId) {
    if (state.viewSessionId && state.activeSessionId === state.viewSessionId && !state.rosterPending) {
      ownershipTone = 'ok';
      ownershipValue = `✓ 已属最近场次（${escapeHtml(viewLabel)}）`;
    } else if (state.rosterPending) {
      ownershipTone = 'warn';
      ownershipValue = `切换中：选择 ${escapeHtml(activeLabel)}；视图仍为 ${escapeHtml(viewLabel)}`;
    } else {
      ownershipTone = 'bad';
      ownershipValue = `选择 ${escapeHtml(activeLabel)} 与视图 ${escapeHtml(viewLabel)} 不一致`;
    }
  }
  const consistency = state.consistency;
  const consistencyTone = consistency ? (consistency.ok ? 'ok' : 'bad') : '';
  const consistencyValue = consistency
    ? consistency.ok
      ? `✓ 通过 · ${state.viewCues.length} 条往返一致`
      : `✗ ${consistency.mismatches.length} 处不一致`
    : '等待字幕与名单';
  const internalTone = counts.internalRequests === 0 ? 'ok' : 'bad';
  const markerTone = counts.markerHits === 0 ? 'ok' : 'bad';
  els.verdictStrip.innerHTML = [
    verdictChip({ id: 'ownership', label: '最近场次归属（播放=下载）', value: ownershipValue, tone: ownershipTone }),
    verdictChip({ id: 'consistency', label: '播放 ↔ 下载 一致性', value: consistencyValue, tone: consistencyTone }),
    verdictChip({ id: 'stale', label: '旧名单晚到回执', value: `世代守卫丢弃 ${state.staleRejections} 份`, tone: state.staleRejections > 0 ? 'ok' : '' }),
    verdictChip({ id: 'internal', label: '内审专用字幕响应数', value: `${counts.internalRequests} 次${counts.internalRequests === 0 ? '（冷页零请求）' : ''}`, tone: internalTone }),
    verdictChip({ id: 'marker', label: '含实名注解副本响应', value: `${counts.markerHits} 份命中专属标记`, tone: markerTone }),
    verdictChip({ id: 'bytes', label: '外放路径响应体量', value: `${counts.bytes.toLocaleString()} B（仅合成 JSON）`, tone: '' })
  ].join('');
}

function renderMapping(state) {
  if (!state.roster) {
    els.mappingPanel.innerHTML = `<div class="loading-overlay"><span class="spinner"></span>等待${
      state.activeSessionId ? `场次 ${state.activeSessionId} ` : ''
    }名单回执…</div>`;
    els.mappingHint.textContent = '尚未提交';
    els.mapStatus.innerHTML = state.rosterPending
      ? '<span class="pill warn">名单回执在途；旧回执将按世代丢弃</span>'
      : '<span class="pill">未加载</span>';
    return;
  }
  els.mappingHint.textContent = `${state.viewSessionId} · ${state.session?.label ?? ''}`;
  els.mappingPanel.innerHTML = state.roster
    .map(
      (entry) => `<div class="map-row"><span class="real">${escapeHtml(entry.realName)}</span><span class="arrow">→</span><span class="alias ${
        entry.alias === '甲' ? '' : ''
      }" style="color:${entry.alias === '甲' ? 'var(--jia)' : 'var(--yi)'}">${escapeHtml(entry.alias)}</span></div>`
    )
    .join('');
  const pendingPill = state.rosterPending
    ? '<span class="pill warn">新名单回执等待中</span>'
    : '<span class="pill ok">当前视图名单已提交</span>';
  const warnPill = state.warnings.length
    ? `<span class="pill bad">${state.warnings.length} 条字幕署名未覆盖</span>`
    : '<span class="pill ok">全部结构化署名已覆盖</span>';
  els.mapStatus.innerHTML = `${pendingPill}${warnPill}<span class="pill">generation=${state.generation}</span><span class="pill">旧回执丢弃=${state.staleRejections}</span>`;
}

function renderCueList(state) {
  els.cueCountHint.textContent = state.viewCues.length
    ? `${state.viewCues.length} 条 · 重叠对 ${state.overlaps.length} 组（题面重点：跨分片 c3/c4）`
    : '';
  if (state.sourceCues.length === 0) {
    els.cueList.innerHTML = '<div style="color:var(--muted);padding:8px 2px">字幕分片未到齐…</div>';
    return;
  }
  const overlapIds = new Set();
  for (const pair of state.overlaps) {
    overlapIds.add(pair.aId);
    overlapIds.add(pair.bId);
  }
  els.cueList.innerHTML = state.viewCues
    .map((cue) => {
      const isOverlap = overlapIds.has(cue.id);
      return `<div class="cue-item ${isOverlap ? 'overlap' : ''}">
        <div class="cue-head">
          <span class="speaker-badge ${aliasBadgeClass(cue.speakerAlias)}" style="min-width:1.5em;height:1.5em;font-size:11px">${escapeHtml(
            cue.speakerAlias
          )}</span>
          <span class="cue-time">${formatClock(cue.startMs)} → ${formatClock(cue.endMs)}（${cue.startMs}–${cue.endMs}ms）</span>
          <span>#${escapeHtml(cue.id)}</span>
          ${isOverlap ? '<span class="overlap-flag">⚠ 时间重叠</span>' : ''}
        </div>
        <div class="cue-text">${renderInlineHtml(cue.text)}</div>
      </div>`;
    })
    .join('');
}

function renderExport(state) {
  const ready = state.viewCues.length > 0 && state.warnings.length === 0 && !!state.consistency?.ok;
  els.downloadVtt.disabled = !ready;
  els.copyVtt.disabled = !ready;
  if (ready) {
    // 预览与下载走同一个 buildExport；silent 仅抑制事件，内容构建完全一致。
    try {
      els.vttPreview.textContent = ctrl.buildExport({ silent: true }).content;
    } catch (error) {
      els.vttPreview.textContent = `（预览不可用：${error.message}）`;
    }
  } else if (state.viewCues.length > 0 && state.warnings.length > 0) {
    els.vttPreview.textContent = `存在名单未覆盖的署名：${state.warnings.map((w) => w.speaker).join('、')}`;
  } else {
    els.vttPreview.textContent = '导出内容将在此预览…';
  }
  els.playToggle.disabled = state.viewCues.length === 0;
  els.restart.disabled = state.viewCues.length === 0;
  els.seek.disabled = state.viewCues.length === 0;
}

function renderNet(log) {
  const counts = log.counts();
  els.netSummary.textContent = `${counts.total} 个响应 · ${counts.bytes} B`;
  if (log.entries.length === 0) {
    els.netTbody.innerHTML = '<tr><td colspan="5" style="color:var(--muted);padding:14px;text-align:center">尚无请求</td></tr>';
    return;
  }
  els.netTbody.innerHTML = log.entries
    .map((entry) => {
      const flags = [];
      if (entry.internalUrl) flags.push('<span class="badge-flag internal">INTERNAL URL</span>');
      if (entry.markerHit) flags.push('<span class="badge-flag marker">实名注解标记</span>');
      if (entry.simulatedDelayMs) flags.push(`<span class="badge-flag delay">延迟+${entry.simulatedDelayMs}ms</span>`);
      if (entry.error) flags.push(`<span class="badge-flag marker">ERR</span>`);
      return `<tr class="${entry.markerHit ? 'flag-marker' : entry.internalUrl ? 'flag-internal' : ''}">
        <td>${entry.id}</td>
        <td class="url">${escapeHtml(shortUrl(entry.url))}${entry.error ? `<div style="color:var(--danger)">${escapeHtml(entry.error)}</div>` : ''}</td>
        <td>${entry.status ?? '…'}</td>
        <td>${entry.bytes ?? 0}</td>
        <td>${flags.join(' ') || '—'}</td>
      </tr>`;
    })
    .join('');
}

const EVENT_LABELS = {
  'manifest-loaded': '清单加载',
  'session-switch': '换场意图',
  'roster-committed': '名单提交',
  'stale-receipt-discarded': '旧回执丢弃',
  'bundle-start': '字幕分片开始',
  'bundle-ready': '字幕到齐合并',
  'bundle-error': '字幕加载失败',
  'view-rebuilt': '视图重建',
  'export-built': '下载构建',
  'internal-loaded': '内审字幕加载',
  'internal-exited': '退出内审',
  'internal-error': '内审加载失败',
  'boot-error': '启动失败',
  'roster-error': '名单失败'
};

function eventDetail(event) {
  switch (event.type) {
    case 'session-switch':
      return `→ ${event.sessionId}（generation=${event.generation}）${event.label ?? ''}`;
    case 'roster-committed':
      return `${event.sessionId}：${event.mapping}`;
    case 'stale-receipt-discarded':
      return `${event.sessionId} 回执（gen=${event.receivedGeneration}）晚于当前 gen=${event.currentGeneration}，已丢弃；映射 ${event.mapping}`;
    case 'bundle-ready':
      return `${event.cueCount} 条，重叠对 ${event.overlapPairs} 组`;
    case 'view-rebuilt':
      return `${event.sessionId}：${event.cueCount} 条，一致性 ${event.consistencyOk ? 'ok' : 'fail'}`;
    case 'export-built':
      return `${event.filename}（${event.cueCount} 条，一致性 ${event.consistencyOk ? 'ok' : 'fail'}）`;
    case 'internal-loaded':
      return `${event.url}；注解 ${event.annotations} 条；标记命中=${event.markerHit}`;
    case 'manifest-loaded':
      return `场次 ${(event.sessions || []).join(', ')}`;
    default:
      return event.message ? event.message : JSON.stringify({ ...event, seq: undefined, at: undefined, type: undefined });
  }
}

function renderEvents(state) {
  const rows = state.events.slice(-70).reverse();
  if (rows.length === 0) {
    els.eventLog.innerHTML = '<div style="color:var(--muted);padding:4px 6px">等待事件…</div>';
    return;
  }
  els.eventLog.innerHTML = rows
    .map(
      (ev) => `<div class="event-row type-${ev.type}">
        <span class="ev-seq">#${ev.seq}</span>
        <span class="ev-type">${escapeHtml(EVENT_LABELS[ev.type] ?? ev.type)}</span>
        <span class="ev-detail">${escapeHtml(eventDetail(ev))}</span>
      </div>`
    )
    .join('');
}

function renderInternal(state) {
  if (!state.internal) {
    els.internalSlot.innerHTML = '';
    els.seatTag.textContent = '外放席 · 冷页';
    els.seatTag.classList.remove('internal');
    return;
  }
  const data = state.internal.data;
  els.seatTag.textContent = '内审席 · 实名注解版';
  els.seatTag.classList.add('internal');
  const rosterRows = (data.rosterAnnotation || [])
    .map((a) => `<div class="annotation-card"><div class="an-head">${escapeHtml(a.realName)} → <span style="color:var(--danger)">${escapeHtml(
      a.externalAlias
    )}</span></div><div class="an-note">${escapeHtml(a.annotation)}</div></div>`)
    .join('');
  const annotationCards = (data.annotations || [])
    .map(
      (a) => `<div class="annotation-card"><div class="an-head">#${escapeHtml(a.cueId)} · ${escapeHtml(
        a.speakerRealName
      )} → ${escapeHtml(a.externalAlias)}</div><div class="an-note">${escapeHtml(a.note)}</div></div>`
    )
    .join('');
  els.internalSlot.innerHTML = `
    <div class="internal-panel">
      <div class="internal-banner">⚠ 内审专用副本（含实名注解）· ${escapeHtml(data.title ?? '')}</div>
      <div class="card-body">
        <p style="font-size:12px;color:#f3c9c9;margin:0 0 8px">${escapeHtml(data.banner ?? '')}</p>
        <div class="an-head" style="margin:10px 0 2px">名单实名注解</div>
        ${rosterRows}
        <div class="an-head" style="margin:12px 0 2px">逐条字幕注解（${(data.annotations || []).length}）</div>
        ${annotationCards}
        <button class="btn" id="exit-review" type="button" style="margin-top:12px">退出内审席并清除内存副本</button>
      </div>
    </div>`;
  $('exit-review')?.addEventListener('click', () => {
    ctrl.exitInternalReview();
    els.reviewAck.checked = false;
    els.enterReview.disabled = true;
    toast('已退出内审席，内存中的注解副本引用已清除');
  });
}

function render() {
  const state = ctrl.getState();
  const counts = netLog.counts();
  document.querySelectorAll('.session-tab').forEach((button) => {
    button.setAttribute('aria-pressed', String(button.dataset.session === state.activeSessionId));
  });
  renderTabMaps();
  renderVerdicts(state, counts);
  renderMapping(state);
  renderCueList(state);
  renderExport(state);
  renderNet(netLog);
  renderEvents(state);
  renderInternal(state);
  updateStage();
}

// ---------- 题面竞态脚本 ----------
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function evaluateRaceResult(raceCtrl, raceNet) {
  const state = raceCtrl.getState();
  const counts = raceNet.counts();
  const exportModel = state.lastExport?.model ?? null;
  const consistencyOk = Boolean(state.lastExport?.consistency?.ok);
  const byId = new Map((exportModel?.cues ?? []).map((c) => [c.id, c]));
  const c1 = byId.get('c1');
  const c2 = byId.get('c2');
  const c3 = byId.get('c3');
  const c4 = byId.get('c4');
  const c1BodyPreserved = Boolean(
    c1 && c1.text.includes('林岚') && c1.text.includes('周屿') && c1.text.includes('<i>别急</i>')
  );
  const overlapOk =
    c3 && c4 &&
    c3.startMs === 8000 && c3.endMs === 12000 && c3.speakerAlias === '乙' &&
    c4.startMs === 9500 && c4.endMs === 13500 && c4.speakerAlias === '甲' &&
    c3.text.includes('<i>两件事同时做</i>') && c4.text.includes('<i>我跟你一起</i>');
  const checks = [
    {
      key: 'ownership',
      title: '播放与下载归属最近场次（场次二）',
      pass: state.activeSessionId === 'show-02' && state.viewSessionId === 'show-02' && !state.rosterPending,
      detail: `active=${state.activeSessionId}，view=${state.viewSessionId}，pending=${state.rosterPending}`
    },
    {
      key: 'stale',
      title: '旧场次一名单的晚到回执被世代守卫丢弃',
      pass: state.staleRejections >= 1,
      detail: `staleRejections=${state.staleRejections}（事件日志含 stale-receipt-discarded）`
    },
    {
      key: 'alias',
      title: '新名单署名生效：林岚→乙、周屿→甲',
      pass: c1?.speakerAlias === '乙' && c2?.speakerAlias === '甲',
      detail: `c1=${c1?.speakerAlias}（林岚），c2=${byId.get('c2')?.speakerAlias}（周屿）`
    },
    {
      key: 'body',
      title: '正文不变：同名字面词与斜体原样保留',
      pass: c1BodyPreserved,
      detail: c1?.text ?? '（无导出模型）'
    },
    {
      key: 'consistency',
      title: '播放模型与下载 VTT 的署名/起止/正文逐字段一致',
      pass: consistencyOk,
      detail: consistencyOk ? `${exportModel.cues.length} 条全部往返一致` : JSON.stringify(state.lastExport?.consistency?.mismatches?.slice(0, 3) ?? null)
    },
    {
      key: 'overlap',
      title: '两条重叠字幕 c3/c4 的起止与署名在播放/下载中一致',
      pass: Boolean(overlapOk),
      detail: `c3=${c3 ? `${c3.startMs}-${c3.endMs}/${c3.speakerAlias}` : '—'}；c4=${c4 ? `${c4.startMs}-${c4.endMs}/${c4.speakerAlias}` : '—'}`
    },
    {
      key: 'internal-zero',
      title: '冷页全程内审专用字幕响应数为零',
      pass: counts.internalRequests === 0,
      detail: `internalRequests=${counts.internalRequests}，总响应=${counts.total}`
    },
    {
      key: 'marker-zero',
      title: '网络记录中无含实名注解标记的副本',
      pass: counts.markerHits === 0,
      detail: `markerHits=${counts.markerHits}，外放路径 ${counts.bytes} B`
    }
  ];
  return {
    at: new Date().toISOString(),
    allPass: checks.every((c) => c.pass),
    checks,
    counts,
    finalSessionId: state.viewSessionId,
    staleRejections: state.staleRejections,
    consistencyOk,
    internalRequests: counts.internalRequests,
    markerHits: counts.markerHits
  };
}

function renderRaceResult(result) {
  els.raceResult.classList.add('visible');
  const summary = result.allPass
    ? '✅ 题面全部可观察结果成立：注解随场次翻转、正文不变；旧回执未污染；播放=下载且属最近场次；内审零响应、注解副本零泄漏。'
    : '❌ 存在未通过项，见下：';
  els.raceResult.innerHTML = `
    <div class="race-check ${result.allPass ? 'pass' : 'fail'}" style="margin-bottom:8px">
      <div class="rc-title">${summary}</div>
    </div>
    <div class="race-result-grid">
      ${result.checks
        .map(
          (c) => `<div class="race-check ${c.pass ? 'pass' : 'fail'}">
            <div class="rc-title">${c.pass ? '✓' : '✗'} ${escapeHtml(c.title)}</div>
            <div class="rc-detail">${escapeHtml(c.detail)}</div>
          </div>`
        )
        .join('')}
    </div>`;
}

let raceRunning = false;
async function runRaceScenario() {
  if (raceRunning) return window.__RACE_RESULT__;
  raceRunning = true;
  els.raceRun.disabled = true;
  els.raceRun.textContent = '竞态运行中…';
  els.raceResult.classList.remove('visible');
  els.raceResult.innerHTML = '<div class="race-check"><div class="rc-title">竞态脚本运行中…（约 1.2 秒）</div></div>';

  // 每次竞态使用独立网络记录，避免与普通启动的在途请求混淆。
  netUnsubscribe();
  netLog = createNetworkLog();
  netUnsubscribe = netLog.subscribe(() => render());

  const raceCtrl = createController({ transport: buildTransport(netLog) });
  unbindController?.();
  unbindController = bindController(raceCtrl);
  ctrl = raceCtrl;
  render();

  // 先等清单提交：boot 在 manifest 就绪后才返回，同时首份场次一名单与两个字幕分片
  // 已按延迟计划发出（S1 回执 1100ms、part1 420ms、part2 760ms）。
  let timelineError = null;
  try {
    await ctrl.boot(MANIFEST_URL);
    // 清单就绪后 260ms 换场次二：此时字幕分片尚未到齐；S2 名单 220ms 快回执先提交，
    // 场次一旧名单 1100ms 回执最后到达并被世代守卫丢弃。
    await sleep(Math.round(260 / SPEED));
    await ctrl.switchSession('show-02');
    try {
      await ctrl.whenIdle(15000); // 等待包括旧名单晚回执在内的全部在途请求
    } catch (error) {
      console.error('[race] whenIdle', error);
    }
  } catch (error) {
    timelineError = error;
    console.error('[race] timeline', error);
  }

  let result;
  try {
    ctrl.buildExport(); // 确保 lastExport/一致性已按最终状态生成
    result = evaluateRaceResult(ctrl, netLog);
    if (timelineError) {
      result.allPass = false;
      result.checks.unshift({ key: 'timeline', title: '竞态时间线执行（换场/加载）', pass: false, detail: timelineError.message });
    }
  } catch (error) {
    result = {
      allPass: false,
      checks: [{ key: 'export', title: '导出构建', pass: false, detail: error.message }],
      counts: netLog.counts(),
      finalSessionId: ctrl.getState().viewSessionId,
      staleRejections: ctrl.getState().staleRejections,
      consistencyOk: false,
      internalRequests: netLog.counts().internalRequests,
      markerHits: netLog.counts().markerHits
    };
  }
  window.__RACE_RESULT__ = result;
  renderRaceResult(result);
  render();
  raceRunning = false;
  els.raceRun.disabled = false;
  els.raceRun.textContent = '▶ 复现题面竞态';
  toast(result.allPass ? '竞态核验全部通过' : '竞态核验存在失败项，请查看结果卡片', result.allPass ? 'info' : 'error');
  return result;
}

els.raceRun.addEventListener('click', () => {
  runRaceScenario().catch((error) => {
    console.error(error);
    toast(`竞态脚本异常：${error.message}`, 'error');
    raceRunning = false;
    els.raceRun.disabled = false;
    els.raceRun.textContent = '▶ 复现题面竞态';
  });
});

// 供浏览器自动化 / CDP 冒烟使用的只读 + 动作入口。
window.__SCREENING__ = {
  version: '1.0.0',
  get state() {
    return ctrl.getState();
  },
  get net() {
    return netLog.entries;
  },
  netCounts: () => netLog.counts(),
  waitIdle: () => ctrl.whenIdle(),
  race: () => runRaceScenario(),
  raceResult: () => window.__RACE_RESULT__ ?? null,
  exportVtt: () => ctrl.buildExport().content,
  downloadExternal,
  enterReview: () => ctrl.enterInternalReview(),
  exitReview: () => ctrl.exitInternalReview()
};

// ---------- 启动 ----------
render();
if (RACE_AUTO) {
  runRaceScenario().catch((error) => console.error('[auto-race]', error));
} else {
  ctrl.boot(MANIFEST_URL).catch((error) => {
    toast(`启动失败：${error.message}（请通过本地 HTTP 静态服务打开本页）`, 'error');
  });
}
updateStage();
