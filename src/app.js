// 应用入口（首屏）。
// 架构要点（对应题面验收）：
// 1. 首屏只有 #ready-button 一个主操作，且它是普通 HTML 按钮，不等待任何可选模块；
// 2. 本文件静态依赖只有 session-model（小型场次数据）与 scale-loader（加载器本身不
//    引入刻度脚本），所以首屏模块瀑布中对 scale-panel.js 的请求数为 0；
// 3. 点击就绪按钮只走本地确定性数据，同一任务内渲染结果，不触发刻度模块；
// 4. 打开刻度面板时才调用 scaleLoader.load() 动态 import，加载器记忆化保证整次访问一次。

import {
  SESSIONS,
  DEFAULT_SESSION_ID,
  readSessionIdFromLocation,
  resolveSession,
  buildReadyView,
} from './session-model.js';
import { scaleLoader } from './scale-loader.js';

const $ = (id) => document.getElementById(id);

const state = {
  resolution: resolveSession(readSessionIdFromLocation()),
  /** @type {import('./session-model.js').Session | null} */
  session: null,
  readyView: null,
  readyClicked: false,
  panelOpen: false,
  panelLoading: false,
  scaleModule: null,
  lastReadyLatencyMs: null,
  readyButtonReadyAtMs: null,
  phase: 'boot',
};

/** 测试/核验钩子：只读状态快照 + 可编排动作（自动化测试优先使用真实 CDP 输入）。 */
window.__APP__ = {
  version: '1.0.0',
  getState() {
    return {
      phase: state.phase,
      ok: state.resolution.ok,
      requestedId: state.resolution.requestedId,
      sessionId: state.session?.id ?? null,
      releaseLabel: state.readyView?.releaseLabel ?? state.session?.releaseLabel ?? null,
      readyClicked: state.readyClicked,
      panelOpen: state.panelOpen,
      panelLoading: state.panelLoading,
      scaleLoaded: state.scaleModule !== null,
      scaleLoadCount: scaleLoader.loadedModule ? 1 : 0,
      lastReadyLatencyMs: state.lastReadyLatencyMs,
      readyButtonReadyAtMs: state.readyButtonReadyAtMs,
    };
  },
  async openScalePanel() {
    return openScalePanel();
  },
  closeScalePanel() {
    closeScalePanel();
  },
  async selectSession(id) {
    applySession(id);
  },
};

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/** 把当前场次编号同步到首屏按钮、场次行与面板头部。 */
function renderSessionIdentity(session) {
  const sessionIdEl = $('session-id');
  if (sessionIdEl) sessionIdEl.textContent = session.id;

  const button = $('ready-button');
  if (button) {
    button.dataset.sessionId = session.id;
    button.setAttribute('aria-label', `查看场次 ${session.id} 的就绪结果`);
    button.replaceChildren();
    button.appendChild(el('span', 'btn__label', '查看就绪结果'));
    button.appendChild(el('span', 'btn__session', `场次 ${session.id}`));
  }

  const panelSession = $('scale-panel-session-id');
  if (panelSession) panelSession.textContent = session.id;

  const panelLabel = $('scale-panel-release-label');
  if (panelLabel) {
    panelLabel.textContent = session.releaseLabel;
    panelLabel.dataset.testid = 'scale-release-label';
  }

  const select = $('scale-session-select');
  if (select) select.value = session.id;

  // 同步地址栏，便于刷新/分享同一场次（不触发刷新）。
  try {
    const url = new URL(window.location.href);
    url.searchParams.set('session', session.id);
    window.history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
  } catch {
    // 某些 file:// 或受限环境下 History API 不可用，忽略即可。
  }
}

function populateSessionSelect() {
  const select = $('scale-session-select');
  if (!select) return;
  select.replaceChildren();
  for (const session of SESSIONS) {
    const option = document.createElement('option');
    option.value = session.id;
    option.textContent = `${session.id} · ${session.name}`;
    select.appendChild(option);
  }
}

/** 渲染首次点击后的就绪结果卡片（含“打开刻度面板”入口）。 */
function renderReadyResult(view, { showClickLatency = true } = {}) {
  const box = $('ready-result');
  if (!box) return;
  box.hidden = false;
  box.dataset.state = 'ready';
  box.classList.remove('ready-result--error');
  box.setAttribute('role', 'status');
  box.setAttribute('aria-label', `场次 ${view.sessionId} 的就绪结果`);
  box.replaceChildren();

  const head = el('div', 'ready-result__head');
  head.appendChild(el('h3', 'ready-result__heading', `就绪结果 · ${view.sessionId}`));
  const badge = el('span', 'badge badge--ok', view.statusText);
  badge.id = 'ready-status-text';
  head.appendChild(badge);
  box.appendChild(head);

  const grid = el('dl', 'result-grid');
  const rows = [
    ['场次编号', view.sessionId, 'ready-session-id'],
    ['场次名称', view.sessionName, 'ready-session-name'],
    ['发行标签', view.releaseLabel, 'ready-release-label'],
    ['发行编号', view.releaseCode, 'ready-release-code'],
    ['就绪说明', view.summary, 'ready-summary'],
  ];
  for (const [term, value, id] of rows) {
    const dt = el('dt', '', term);
    const dd = el('dd', '', value);
    dd.id = id;
    if (id === 'ready-release-label') dd.dataset.testid = 'release-label';
    grid.append(dt, dd);
  }
  box.appendChild(grid);

  const actions = el('div', 'ready-result__actions');
  const openButton = el('button', 'btn btn--secondary', `打开刻度面板（${view.sessionId}）`);
  openButton.type = 'button';
  openButton.id = 'open-scale-button';
  openButton.dataset.testid = 'open-scale-button';
  openButton.addEventListener('click', () => { void openScalePanel(); });
  actions.appendChild(openButton);
  box.appendChild(actions);

  if (showClickLatency) {
    const latencyText = state.lastReadyLatencyMs !== null
      ? `就绪结果在点击后 ${state.lastReadyLatencyMs.toFixed(2)} ms 内渲染（未等待任何刻度模块）。`
      : '就绪结果已同步渲染（未等待任何刻度模块）。';
    box.appendChild(el('p', 'latency-note', latencyText));
  } else {
    box.appendChild(el('p', 'latency-note',
      `已随面板切换到场次 ${view.sessionId}，就绪结果与发行标签同步更新；刻度模块复用已加载实例，不重复下载。`));
  }
}

function renderUnknownReadyResult(requestedId) {
  const box = $('ready-result');
  if (!box) return;
  box.hidden = false;
  box.dataset.state = 'unknown';
  box.classList.add('ready-result--error');
  box.setAttribute('role', 'alert');
  box.replaceChildren();

  const head = el('div', 'ready-result__head');
  head.appendChild(el('h3', 'ready-result__heading', '无法显示该场次的就绪结果'));
  head.appendChild(el('span', 'badge badge--error', '场次未知'));
  box.appendChild(head);

  const p = el('p', '', `请求的场次编号 “${requestedId || '（空）'}” 不在合成场次目录中，因此没有可匹配的发行标签或刻度标识。`);
  p.style.margin = '0 0 14px';
  box.appendChild(p);

  const link = document.createElement('a');
  link.className = 'btn btn--secondary';
  link.id = 'unknown-reset-link';
  link.href = `./index.html?session=${encodeURIComponent(DEFAULT_SESSION_ID)}`;
  link.textContent = `返回默认场次 ${DEFAULT_SESSION_ID}`;
  box.appendChild(link);
}

function renderUnknownSession(requestedId) {
  const errorCard = $('session-error');
  const unknownId = $('unknown-session-id');
  if (unknownId) unknownId.textContent = requestedId || '（空）';
  if (errorCard) errorCard.hidden = false;

  const sessionIdEl = $('session-id');
  if (sessionIdEl) sessionIdEl.textContent = requestedId ? `未知：${requestedId}` : '未指定场次';

  const button = $('ready-button');
  if (button) {
    button.dataset.sessionId = requestedId || '';
    button.setAttribute('aria-label', `查看场次 ${requestedId || '未指定'} 的就绪结果`);
    button.replaceChildren();
    button.appendChild(el('span', 'btn__label', '查看就绪结果'));
    button.appendChild(el('span', 'btn__session', `场次 ${requestedId || '未识别'}`));
  }
}

function handleReadyClick() {
  const startedAt = performance.now();
  if (!state.session) {
    renderUnknownReadyResult(state.resolution.requestedId);
    state.lastReadyLatencyMs = performance.now() - startedAt;
    document.dispatchEvent(new CustomEvent('app:ready-result', {
      detail: { ok: false, requestedId: state.resolution.requestedId, latencyMs: state.lastReadyLatencyMs },
    }));
    return;
  }

  const view = buildReadyView(state.session);
  state.readyView = view;
  state.readyClicked = true;
  renderReadyResult(view);
  state.lastReadyLatencyMs = performance.now() - startedAt;

  // 用实际耗时文案刷新一次（renderReadyResult 内使用的是上一次值，这里直接更新脚注）。
  const note = document.querySelector('.ready-result .latency-note');
  if (note) note.textContent = `就绪结果在点击后 ${state.lastReadyLatencyMs.toFixed(2)} ms 内渲染（未等待任何刻度模块）。`;

  document.dispatchEvent(new CustomEvent('app:ready-result', {
    detail: { ok: true, ...view, latencyMs: state.lastReadyLatencyMs },
  }));
}

function renderScaleBody(module) {
  const body = $('scale-panel-body');
  if (!body || !state.session) return;
  const result = module.renderScaleContent(body, state.session);
  document.dispatchEvent(new CustomEvent('app:scale-rendered', {
    detail: { sessionId: state.session.id, ...result },
  }));
}

function renderScaleError(error) {
  const body = $('scale-panel-body');
  if (!body) return;
  body.replaceChildren();
  const box = el('div', 'scale-error');
  box.setAttribute('role', 'alert');
  box.appendChild(el('p', '', `刻度模块加载失败：${error?.message || error}`));
  const retry = el('button', 'btn btn--secondary', '重试加载刻度面板');
  retry.type = 'button';
  retry.id = 'scale-retry-button';
  retry.addEventListener('click', () => { void openScalePanel(); });
  box.appendChild(retry);
  body.appendChild(box);
}

async function openScalePanel() {
  if (state.resolution.ok === false && !state.session) return;

  const panel = $('scale-panel');
  if (panel) panel.hidden = false;
  state.panelOpen = true;

  // 已加载过：直接复用模块重新渲染，不产生任何网络请求。
  if (state.scaleModule) {
    renderScaleBody(state.scaleModule);
    return;
  }
  if (state.panelLoading) return;

  state.panelLoading = true;
  const body = $('scale-panel-body');
  if (body) {
    body.replaceChildren();
    body.appendChild(el('p', 'scale-loading', '刻度脚本是可选模块，正在按需下载（测试服务器可人为延迟约 300ms）…'));
  }
  const openButton = $('open-scale-button');
  if (openButton) {
    openButton.disabled = true;
    openButton.dataset.loading = 'true';
  }

  try {
    const module = await scaleLoader.load();
    state.scaleModule = module;
    state.panelLoading = false;
    renderScaleBody(module);
    const btn = $('open-scale-button');
    if (btn) {
      btn.disabled = false;
      delete btn.dataset.loading;
      btn.textContent = `重新打开刻度面板（${state.session.id}）`;
    }
  } catch (error) {
    state.panelLoading = false;
    const btn = $('open-scale-button');
    if (btn) {
      btn.disabled = false;
      delete btn.dataset.loading;
    }
    renderScaleError(error);
    document.dispatchEvent(new CustomEvent('app:scale-error', { detail: { message: String(error?.message || error) } }));
  }
}

function closeScalePanel() {
  const panel = $('scale-panel');
  if (panel) panel.hidden = true;
  state.panelOpen = false;
  const openButton = $('open-scale-button');
  if (openButton && !openButton.disabled) openButton.focus();
}

/** 面板内切换场次：单一数据源更新首屏按钮/就绪结果/面板头部与刻度内容。 */
function applySession(rawId) {
  const resolved = resolveSession(rawId);
  if (!resolved.ok) {
    renderUnknownSession(resolved.requestedId);
    state.resolution = resolved;
    state.session = null;
    return;
  }
  state.resolution = { ok: true, requestedId: resolved.session.id, session: resolved.session };
  state.session = resolved.session;
  renderSessionIdentity(state.session);
  if (state.readyClicked) {
    renderReadyResult(buildReadyView(state.session), { showClickLatency: false });
  }
  if (state.panelOpen && state.scaleModule) {
    renderScaleBody(state.scaleModule);
  }
  document.dispatchEvent(new CustomEvent('app:session-change', {
    detail: { sessionId: state.session.id },
  }));
}

function init() {
  populateSessionSelect();

  const readyButton = $('ready-button');
  if (readyButton) readyButton.addEventListener('click', handleReadyClick);

  const closeButton = $('close-scale-button');
  if (closeButton) closeButton.addEventListener('click', closeScalePanel);

  const select = $('scale-session-select');
  if (select) {
    select.addEventListener('change', () => applySession(select.value));
  }

  if (state.resolution.ok) {
    state.session = state.resolution.session;
    renderSessionIdentity(state.session);
  } else {
    renderUnknownSession(state.resolution.requestedId);
  }

  state.phase = 'ready-idle';
  state.readyButtonReadyAtMs = performance.now();
  window.__APP_READY__ = true;
  document.documentElement.dataset.appReady = 'true';
  document.dispatchEvent(new CustomEvent('app:ready', { detail: window.__APP__.getState() }));
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init, { once: true });
} else {
  init();
}
