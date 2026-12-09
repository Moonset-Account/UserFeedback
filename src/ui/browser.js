/**
 * 图版浏览器 UI 控制器（入口模块）。
 *
 * 交互契约：
 *  - 首屏不请求任何图版数据，只加载目录；
 *  - 点击一张图版 => 同一组内并发发出 coordinates / annotations 两条独立请求；
 *  - 汇合门（450ms）校验两份响应的图版名 + 修订编号与选中项一致后，
 *    才在同一帧把两个图层写入 SVG 并揭示舞台；
 *  - 切换图版会中止旧会话并令旧 seq 失效，迟到响应永远无法渲染；
 *  - 仅打开琥珀/蓝/绿中的两张时，第三张不会产生任何请求（请求计划由点击驱动）。
 */

import { ConvergenceCode, createConvergenceGate } from '../core/convergence.js';
import {
  countIssuedByPlate,
  createInitialSelectionState,
  createStore,
  selectionReducer,
} from '../core/selection.js';
import { detectTransport } from '../core/transport.js';
import { clearLayers, renderBundle } from './render-layer.js';

const WINDOW_MS = 450;
const COLOR_SHORT = { amber: '琥珀', blue: '蓝', green: '绿' };

const faultParam = new URLSearchParams(window.location.search).get('fault');

const $ = (id) => document.getElementById(id);

const els = {
  modeBadge: $('mode-badge'),
  windowMsText: $('window-ms-text'),
  windowMsInline: $('window-ms-inline'),
  plateList: $('plate-list'),
  accessCounts: $('access-counts'),
  requestLog: $('request-log'),
  clearLog: $('clear-log'),
  selectionId: $('selection-id'),
  identityBadges: $('identity-badges'),
  identityCoord: $('identity-coord'),
  identityAnn: $('identity-ann'),
  matchPill: $('match-pill'),
  statusPill: $('status-pill'),
  stage: $('stage'),
  overlay: $('stage-overlay'),
  overlayCard: $('overlay-card'),
  overlayIcon: $('overlay-icon'),
  overlayTitle: $('overlay-title'),
  overlayDetail: $('overlay-detail'),
  branchState: $('branch-state'),
  branchCoordinatesText: $('branch-coordinates-text'),
  branchAnnotationsText: $('branch-annotations-text'),
  overlayActions: $('overlay-actions'),
  mergePanel: $('merge-panel'),
  markerCoords: $('marker-coords'),
  markerLabels: $('marker-labels'),
  markerCommit: $('marker-commit'),
  timingCoords: $('timing-coords'),
  timingLabels: $('timing-labels'),
  timingCommit: $('timing-commit'),
  coordLayer: $('coord-layer'),
  labelLayer: $('label-layer'),
};

els.windowMsText.textContent = String(WINDOW_MS);
if (els.windowMsInline) els.windowMsInline.textContent = String(WINDOW_MS);
els.mergePanel.dataset.windowMs = String(WINDOW_MS);

const store = createStore(selectionReducer, createInitialSelectionState());
/** @type {Map<string, any>} */
let platesById = new Map();
let transport = null;
/** 当前会话的 AbortController；切换 / 复位时中止旧请求。 */
let currentAbort = null;
/** 请求台账（UI 观察用；权威计数另见 mock 服务台账与浏览器网络事件）。 */
const logEntries = [];

const ICONS = {
  idle: `<svg viewBox="0 0 48 48" width="56" height="56" aria-hidden="true">
    <rect x="6" y="8" width="36" height="32" rx="3" fill="none" stroke="currentColor" stroke-width="2"/>
    <path d="M10 32 L20 22 L27 28 L38 16" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>
    <circle cx="20" cy="22" r="2.6" fill="currentColor"/><circle cx="38" cy="16" r="2.6" fill="currentColor"/>
  </svg>`,
  loading: `<svg class="spinner" viewBox="0 0 48 48" width="48" height="48" aria-hidden="true">
    <circle cx="24" cy="24" r="18" fill="none" stroke="currentColor" stroke-opacity="0.25" stroke-width="4"/>
    <path d="M42 24 a18 18 0 0 0 -18 -18" fill="none" stroke="currentColor" stroke-width="4" stroke-linecap="round"/>
  </svg>`,
  error: `<svg viewBox="0 0 48 48" width="52" height="52" aria-hidden="true">
    <path d="M24 6 L44 40 L4 40 Z" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linejoin="round"/>
    <path d="M24 19 V29" stroke="currentColor" stroke-width="3" stroke-linecap="round"/>
    <circle cx="24" cy="34.5" r="2.2" fill="currentColor"/>
  </svg>`,
};

function formatClock(date) {
  const pad = (n, w = 2) => String(n).padStart(w, '0');
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}.${pad(date.getMilliseconds(), 3)}`;
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/* ---------------- 目录与卡片 ---------------- */

function renderPlateCards(plates) {
  els.plateList.replaceChildren();
  for (const plate of plates) {
    const card = el('button', 'plate-card');
    card.type = 'button';
    card.dataset.plate = plate.id;
    card.setAttribute('aria-pressed', 'false');
    card.style.setProperty('--plate-color', plate.color);

    const swatch = el('span', 'plate-swatch');
    swatch.setAttribute('aria-hidden', 'true');

    const body = el('span', 'plate-card-body');
    body.appendChild(el('span', 'plate-name', plate.name));
    body.appendChild(el('span', 'plate-meta', `${plate.sheetCode} · 修订 ${plate.revision}`));
    body.appendChild(el('span', 'plate-topic', plate.topic));

    const open = el('span', 'plate-open', '打开图版 →');
    card.append(swatch, body, open);
    card.addEventListener('click', () => void selectPlate(plate.id));
    els.plateList.appendChild(card);
  }
}

function renderAccessCounts(plates) {
  els.accessCounts.replaceChildren();
  for (const plate of plates) {
    const row = el('div', 'ac-row');
    row.dataset.plate = plate.id;
    const dot = el('span', 'ac-dot');
    dot.style.background = plate.color;
    dot.setAttribute('aria-hidden', 'true');
    row.appendChild(dot);
    row.appendChild(el('span', 'ac-name', COLOR_SHORT[plate.id] ?? plate.name));
    const counts = el('span', 'ac-count');
    const cCoord = el('b', 'ac-num', '0');
    cCoord.dataset.countContent = 'coordinates';
    const cAnn = el('b', 'ac-num', '0');
    cAnn.dataset.countContent = 'annotations';
    counts.append(cCoord, document.createTextNode(' 坐标 / '), cAnn, document.createTextNode(' 注名'));
    row.appendChild(counts);
    els.accessCounts.appendChild(row);
  }
}

function renderCounts() {
  const counts = countIssuedByPlate(logEntries);
  for (const plateId of Object.keys(counts)) {
    const row = els.accessCounts.querySelector(`.ac-row[data-plate="${plateId}"]`);
    if (!row) continue;
    row.querySelector('[data-count-content="coordinates"]').textContent = String(counts[plateId].coordinates);
    row.querySelector('[data-count-content="annotations"]').textContent = String(counts[plateId].annotations);
    row.classList.toggle('is-active', counts[plateId].total > 0);
  }
}

/* ---------------- 请求台账 ---------------- */

function shortAddress(address) {
  return address.replace('/api/v1/plates/', '').replace('data/plates/', '');
}

function renderLog() {
  els.requestLog.replaceChildren();
  // 最新在上
  for (const entry of [...logEntries].reverse()) {
    const plate = platesById.get(entry.plateId);
    const li = el('li', 'log-row');
    li.dataset.plate = entry.plateId;
    li.dataset.content = entry.content;
    if (entry.ok === false) li.classList.add(entry.aborted ? 'is-aborted' : 'is-error');
    if (entry.ok === true) li.classList.add('is-ok');

    li.appendChild(el('span', 'log-time', formatClock(entry.at)));
    const plateTag = el('span', 'log-plate', COLOR_SHORT[entry.plateId] ?? entry.plateId);
    if (plate) plateTag.style.color = plate.color;
    li.appendChild(plateTag);
    li.appendChild(el('span', 'log-content', entry.content === 'coordinates' ? '坐标' : '注名'));
    li.appendChild(el('span', 'log-url', shortAddress(entry.address)));

    const statusText = entry.phase === 'start'
      ? '…'
      : entry.aborted
        ? '中止'
        : entry.ok
          ? String(entry.status ?? 200)
          : 'ERR';
    li.appendChild(el('span', 'log-status', statusText));
    li.appendChild(el('span', 'log-ms', entry.ms == null ? '—' : `${entry.ms}ms`));
    li.appendChild(el('span', 'log-rev', entry.revision ? entry.revision : '—'));
    els.requestLog.appendChild(li);
  }
}

/* ---------------- 舞台覆盖层 / 时序面板 ---------------- */

function setBranchRow(key, state, text) {
  const node = key === 'coordinates' ? els.branchCoordinatesText : els.branchAnnotationsText;
  const row = node.closest('li');
  row.dataset.state = state;
  node.textContent = text;
}

function showIdleOverlay() {
  els.overlay.hidden = false;
  els.overlayCard.dataset.kind = 'idle';
  els.overlayIcon.innerHTML = ICONS.idle;
  els.overlayTitle.textContent = '选择一张图版';
  els.overlayDetail.textContent = '点击左侧琥珀、蓝或绿图版卡片；坐标与注名将各自请求，450ms 汇合窗口内按同一图版名与修订编号汇合后首次可见。';
  els.branchState.hidden = true;
  els.overlayActions.replaceChildren();
}

function showLoadingOverlay(plate) {
  els.overlay.hidden = false;
  els.overlayCard.dataset.kind = 'loading';
  els.overlayIcon.innerHTML = ICONS.loading;
  els.overlayTitle.textContent = `正在汇合「${plate.name}」`;
  els.overlayDetail.textContent = `两条独立请求并发进行中；两份响应的图版名与修订编号一致后，图层才会首次可见（窗口 ${WINDOW_MS}ms）。`;
  els.branchState.hidden = false;
  setBranchRow('coordinates', 'waiting', '请求已发出，等待响应…');
  setBranchRow('annotations', 'waiting', '请求已发出，等待响应…');
  els.overlayActions.replaceChildren();
}

function showErrorOverlay(error, plate) {
  els.overlay.hidden = false;
  els.overlayCard.dataset.kind = 'error';
  els.overlayCard.dataset.errorCode = error.code;
  els.overlayIcon.innerHTML = ICONS.error;

  const titles = {
    [ConvergenceCode.TIMEOUT]: '汇合窗口内未到齐',
    [ConvergenceCode.MISMATCH]: '图版 / 修订不一致',
    [ConvergenceCode.FAILED]: '请求失败，无法汇合',
    [ConvergenceCode.SUPERSEDED]: '选择已切换',
  };
  els.overlayTitle.textContent = titles[error.code] ?? '汇合未完成';

  let detail = error.message;
  if (error.code === ConvergenceCode.TIMEOUT) {
    const arrived = Object.entries(error.details?.arrived ?? {}).map(([k, v]) => `${k}=${v}`).join('，');
    detail = `窗口 ${error.details?.windowMs ?? WINDOW_MS}ms 已到（实测 ${error.details?.elapsed ?? '?'}ms）。图层保持隐藏，不会渲染不完整内容。${arrived ? `已到分支：${arrived}` : ''}`;
  } else if (error.code === ConvergenceCode.MISMATCH) {
    detail = (error.details?.problems ?? [error.message]).join('；');
  } else if (error.code === ConvergenceCode.FAILED) {
    detail = (error.details?.failures ?? []).map((f) => `${f.key}: ${f.message}`).join('；') || error.message;
  }
  els.overlayDetail.textContent = detail;
  els.branchState.hidden = true;

  const actions = els.overlayActions;
  actions.replaceChildren();
  const retry = el('button', 'btn btn-primary', '重试汇合');
  retry.type = 'button';
  retry.addEventListener('click', () => void selectPlate(plate.id));
  const back = el('button', 'btn btn-ghost', '返回选择');
  back.type = 'button';
  back.addEventListener('click', resetToIdle);
  actions.append(retry, back);
}

function resetTimingPanel() {
  els.timingCoords.textContent = '—';
  els.timingLabels.textContent = '—';
  els.timingCommit.textContent = '—';
  els.mergePanel.dataset.convergenceMs = '';
  for (const marker of [els.markerCoords, els.markerLabels, els.markerCommit]) {
    marker.style.left = '0%';
    marker.classList.remove('is-set');
  }
}

function updateTiming(timings) {
  els.timingCoords.textContent = `${timings.coordinatesAt} ms`;
  els.timingLabels.textContent = `${timings.annotationsAt} ms`;
  els.timingCommit.textContent = `${timings.committedAt} ms`;
  els.mergePanel.dataset.convergenceMs = String(timings.committedAt);
  const pct = (ms) => `${Math.min(100, (ms / WINDOW_MS) * 100)}%`;
  els.markerCoords.style.left = pct(timings.coordinatesAt);
  els.markerLabels.style.left = pct(timings.annotationsAt);
  els.markerCommit.style.left = pct(timings.committedAt);
  els.markerCoords.classList.add('is-set');
  els.markerLabels.classList.add('is-set');
  els.markerCommit.classList.add('is-set');
}

function updateIdentityBadges(identity) {
  els.identityBadges.hidden = false;
  els.identityCoord.textContent = `${identity.plateName} · ${identity.revision}`;
  els.identityAnn.textContent = `${identity.plateName} · ${identity.revision}`;
  els.matchPill.textContent = `同一图版 ${identity.plateId} · 同一修订 ${identity.revision}`;
}

function renderSelectionHeader(plate) {
  els.selectionId.replaceChildren();
  const dot = el('span', 'sel-dot');
  dot.style.background = plate.color;
  dot.setAttribute('aria-hidden', 'true');
  const name = el('span', 'sel-name', plate.name);
  const meta = el('span', 'sel-meta', `${plate.sheetCode} · 读者选中修订 ${plate.revision}`);
  els.selectionId.append(dot, name, meta);
}

function markCardSelected(plateId) {
  for (const card of els.plateList.querySelectorAll('.plate-card')) {
    const active = card.dataset.plate === plateId;
    card.classList.toggle('is-selected', active);
    card.setAttribute('aria-pressed', String(active));
  }
}

/* ---------------- 选择 / 汇合主流程 ---------------- */

async function selectPlate(plateId) {
  const plate = platesById.get(plateId);
  if (!plate) return;

  // 中止上一张图版尚未完成的请求组（竞态防护的第一道）。
  currentAbort?.abort();
  const ac = new AbortController();
  currentAbort = ac;

  store.dispatch({ type: 'SELECT', plateId });
  const seq = store.getState().seq;

  markCardSelected(plateId);
  renderSelectionHeader(plate);
  els.identityBadges.hidden = true;
  clearLayers(els.coordLayer, els.labelLayer);
  resetTimingPanel();

  els.stage.dataset.state = 'loading';
  els.stage.dataset.layerVisible = 'false';
  delete els.stage.dataset.bundlePlate;
  delete els.stage.dataset.bundleRevision;
  els.statusPill.dataset.state = 'loading';
  els.statusPill.textContent = '汇合中…';
  showLoadingOverlay(plate);

  const addresses = transport.addresses(plateId);
  const expected = { plateId: plate.id, plateName: plate.name, revision: plate.revision };

  const issue = (content, address) => {
    const startedAt = performance.now();
    const entry = {
      phase: 'start',
      plateId,
      content,
      address,
      at: new Date(),
      ms: null,
      ok: null,
      status: null,
      revision: null,
      aborted: false,
    };
    logEntries.push(entry);
    renderLog();
    renderCounts();

    return transport
      .getJson(address, { signal: ac.signal })
      .then(
        (envelope) => {
          entry.phase = 'end';
          entry.ok = true;
          entry.status = 200;
          entry.ms = Math.round(performance.now() - startedAt);
          entry.revision = envelope.revision;
          renderLog();
          return envelope;
        },
        (error) => {
          entry.phase = 'end';
          entry.ok = false;
          entry.ms = Math.round(performance.now() - startedAt);
          entry.aborted = error?.name === 'AbortError';
          entry.errorMessage = error?.message ?? String(error);
          renderLog();
          renderCounts();
          throw error;
        },
      );
  };

  const gate = createConvergenceGate({ windowMs: WINDOW_MS });

  let bundle;
  try {
    bundle = await gate.join(
      {
        coordinates: issue('coordinates', addresses.coordinates),
        annotations: issue('annotations', addresses.annotations),
      },
      expected,
      {
        isCurrent: () => store.getState().seq === seq && currentAbort === ac,
        onBranch: (key, info) => {
          if (store.getState().seq !== seq) return;
          store.dispatch({ type: 'BRANCH_ARRIVED', seq, key, payload: info });
          if (info.ok) {
            setBranchRow(key, 'arrived', `已到齐 ${info.at}ms · 响应修订 ${info.envelope.revision}`);
          } else if (info.error?.name === 'AbortError') {
            setBranchRow(key, 'aborted', '会话已切换，请求中止');
          } else {
            setBranchRow(key, 'failed', `失败：${info.error?.message ?? '未知错误'}`);
          }
        },
      },
    );
  } catch (error) {
    // 旧会话（用户已切换 / 复位）的失败一律静默丢弃。
    if (store.getState().seq !== seq) return;
    if (error.code === ConvergenceCode.SUPERSEDED) return;
    store.dispatch({
      type: 'ERROR',
      seq,
      error: { code: error.code, message: error.message, details: error.details },
    });
    els.stage.dataset.state = 'error';
    els.stage.dataset.layerVisible = 'false';
    els.statusPill.dataset.state = 'error';
    els.statusPill.textContent = error.code === ConvergenceCode.MISMATCH ? '修订不一致' : '汇合未完成';
    showErrorOverlay(error, plate);
    // 终止仍在飞行的慢请求（例如超过窗口的注名）。
    ac.abort();
    if (currentAbort === ac) currentAbort = null;
    return;
  }

  if (store.getState().seq !== seq) return;

  // 原子提交：两层在同一同步任务内构建，随后才揭示舞台。
  renderBundle({ coordinateLayer: els.coordLayer, labelLayer: els.labelLayer }, bundle, plate);
  els.stage.dataset.bundlePlate = bundle.identity.plateId;
  els.stage.dataset.bundleRevision = bundle.identity.revision;
  els.stage.dataset.state = 'ready';
  els.stage.dataset.layerVisible = 'true';
  els.statusPill.dataset.state = 'ready';
  els.statusPill.textContent = '已汇合 · 同图版同修订';
  els.overlay.hidden = true;
  updateIdentityBadges(bundle.identity);
  updateTiming(bundle.timings);
  store.dispatch({ type: 'READY', seq, bundle });
  if (currentAbort === ac) currentAbort = null;
}

function resetToIdle() {
  currentAbort?.abort();
  currentAbort = null;
  store.dispatch({ type: 'RESET' });
  markCardSelected(null);
  els.selectionId.replaceChildren(el('span', 'selection-placeholder', '尚未选择图版'));
  els.identityBadges.hidden = true;
  clearLayers(els.coordLayer, els.labelLayer);
  resetTimingPanel();
  els.stage.dataset.state = 'idle';
  els.stage.dataset.layerVisible = 'false';
  delete els.stage.dataset.bundlePlate;
  delete els.stage.dataset.bundleRevision;
  els.statusPill.dataset.state = 'idle';
  els.statusPill.textContent = '待选择';
  showIdleOverlay();
}

/* ---------------- 启动 ---------------- */

els.clearLog.addEventListener('click', () => {
  logEntries.length = 0;
  renderLog();
  renderCounts();
});

async function boot() {
  showIdleOverlay();
  try {
    transport = await detectTransport({ fault: faultParam });
    els.modeBadge.dataset.mode = transport.mode;
    els.modeBadge.textContent =
      transport.mode === 'api'
        ? `本地 API 模式 · 汇合窗口 ${WINDOW_MS}ms`
        : `静态 JSON 模式 · 汇合窗口 ${WINDOW_MS}ms`;
    const catalog = await transport.getCatalog();
    const plates = catalog.plates ?? [];
    platesById = new Map(plates.map((p) => [p.id, p]));
    if (plates.length === 0) throw new Error('目录中没有图版');
    renderPlateCards(plates);
    renderAccessCounts(plates);
    renderLog();
    renderCounts();
    // 暴露最小调试句柄，供本地核验脚本 / 人工控制台使用（仅 localhost 页面）。
    window.__plateBrowser = {
      selectPlate,
      resetToIdle,
      getState: () => store.getState(),
      getLogEntries: () => logEntries,
      windowMs: WINDOW_MS,
      mode: transport.mode,
      fault: faultParam,
    };
  } catch (error) {
    els.modeBadge.dataset.mode = 'error';
    els.modeBadge.textContent = '数据加载失败';
    els.overlayCard.dataset.kind = 'error';
    els.overlayCard.dataset.errorCode = 'BOOT_FAILED';
    els.overlayIcon.innerHTML = ICONS.error;
    els.overlayTitle.textContent = '图版目录加载失败';
    els.overlayDetail.textContent = `${error?.message ?? error}。请确认已通过本地 HTTP 服务打开本页（见 README）。`;
    const reload = el('button', 'btn btn-primary', '重新加载');
    reload.type = 'button';
    reload.addEventListener('click', () => location.reload());
    els.overlayActions.replaceChildren(reload);
  }
}

void boot();
