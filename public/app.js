import { BadgeHub, ANSWER_EVENT } from '../src/badge-hub.js';

const BADGE_NAME = '打印窗校签';
const BATCH_SIZE = 17;

const els = {
  roundPill: document.getElementById('round-pill'),
  grid: document.getElementById('badge-grid'),
  printGrid: document.getElementById('print-grid'),
  printCount: document.getElementById('print-count'),
  liveCount: document.getElementById('live-count'),
  keepRefs: document.getElementById('keep-print-refs'),
  hint: document.getElementById('hint'),
  log: document.getElementById('log'),
  statRound: document.getElementById('stat-round'),
  statLive: document.getElementById('stat-live'),
  statRetired: document.getElementById('stat-retired'),
  statAnswers: document.getElementById('stat-answers'),
  statLast: document.getElementById('stat-last'),
  eventsBody: document.getElementById('events-body'),
  btnRevision: document.getElementById('btn-revision'),
  btnDuplicate: document.getElementById('btn-duplicate'),
  btnClose: document.getElementById('btn-close'),
  btnNext: document.getElementById('btn-next'),
  btnDelayed: document.getElementById('btn-delayed'),
  btnReset: document.getElementById('btn-reset'),
  btnClearLog: document.getElementById('btn-clear-log'),
};

/** 页面状态：活签由 hub 管理；旧签引用模拟打印窗口。 */
const state = {
  round: 0,
  hub: null,
  /** 打印窗口仍持有的旧签对象引用。 */
  printRefs: [],
  /** 所有已撤签对象（不含打印窗口引用之外的追踪）。 */
  retired: [],
  lastEventId: null,
  lastEventAnswers: 0,
};

let flashTimer = 0;

function createHub() {
  return new BadgeHub({
    onAnswer: (record) => {
      renderLive();
      renderStats();
      flashChip(record.badgeId);
    },
  });
}

function namesForRound(round) {
  return Array.from({ length: BATCH_SIZE }, () => BADGE_NAME);
}

function installRound(round) {
  const badges = state.hub.installBatch(namesForRound(round), { round });
  state.round = round;
  return badges;
}

function log(kind, tag, message) {
  const li = document.createElement('li');
  li.className = kind;
  const time = document.createElement('time');
  time.textContent = new Date().toLocaleTimeString('zh-CN', { hour12: false });
  const tagEl = document.createElement('span');
  tagEl.className = 'tag';
  tagEl.textContent = tag;
  const msg = document.createElement('span');
  msg.className = 'msg';
  msg.innerHTML = message;
  li.append(time, tagEl, msg);
  els.log.prepend(li);
  while (els.log.children.length > 200) els.log.lastElementChild.remove();
}

function chip(badge, { retired = false, answerCount = 0 } = {}) {
  const el = document.createElement('div');
  el.className = `chip${retired ? ' retired' : ''}`;
  el.dataset.badgeId = badge.id;
  if (answerCount > 0) el.classList.add('hit');

  const name = document.createElement('span');
  name.className = 'name';
  name.textContent = badge.name;

  const meta = document.createElement('span');
  meta.className = 'meta';
  meta.textContent = retired
    ? `第 ${badge.round} 轮 · 已摘除监听`
    : `第 ${badge.round} 轮 · 应答 ${answerCount} 次`;

  el.append(name, meta);
  el.title = `id: ${badge.id}｜状态: ${badge.state}｜监听器: ${badge.listenerAttached ? '挂载' : '已摘除'}`;
  return el;
}

function renderLive() {
  const live = state.hub.liveBadges;
  els.grid.replaceChildren(...live.map((badge) => chip(badge, { answerCount: badge.answerLog.length })));
  els.liveCount.textContent = `${live.length} 枚活签`;
  els.roundPill.textContent = `第 ${state.round} 轮`;
}

function renderPrintRefs() {
  els.printGrid.replaceChildren(
    ...state.printRefs.map((badge) => chip(badge, { retired: true, answerCount: badge.answerLog.length })),
  );
  els.printCount.textContent = `${state.printRefs.length} 个引用`;
}

function renderStats() {
  els.statRound.textContent = String(state.round);
  els.statLive.textContent = String(state.hub.liveCount);
  els.statRetired.textContent = String(state.hub.retiredCount);
  els.statAnswers.textContent = String(state.hub.answers.length);
  els.statLast.textContent = state.lastEventId
    ? `${state.lastEventId} · ${state.lastEventAnswers}`
    : '—';

  const byEvent = new Map();
  for (const answer of state.hub.answers) {
    if (!byEvent.has(answer.eventId)) byEvent.set(answer.eventId, { count: 0, rounds: new Set() });
    const entry = byEvent.get(answer.eventId);
    entry.count += 1;
    entry.rounds.add(answer.round);
  }
  const rows = [...byEvent.entries()].map(([eventId, entry]) => {
    const tr = document.createElement('tr');
    const id = document.createElement('td');
    id.textContent = eventId;
    const count = document.createElement('td');
    count.textContent = String(entry.count);
    const rounds = document.createElement('td');
    rounds.textContent = [...entry.rounds].map((r) => `第 ${r} 轮`).join('、');
    tr.append(id, count, rounds);
    return tr;
  });
  els.eventsBody.replaceChildren(...rows);
}

function flashChip(badgeId) {
  const el = els.grid.querySelector(`[data-badge-id="${CSS.escape(badgeId)}"]`);
  if (!el) return;
  el.classList.remove('flash');
  void el.offsetWidth;
  el.classList.add('flash');
  window.clearTimeout(flashTimer);
  flashTimer = window.setTimeout(() => el.classList.remove('flash'), 700);
}

/* ---------- 操作 ---------- */

function dispatchRevision() {
  const result = state.hub.dispatchRevision({ note: '页面改版' });
  state.lastEventId = result.detail.eventId;
  state.lastEventAnswers = result.responded;
  log(
    'info',
    '改版事件',
    `事件 <b>${result.detail.eventId}</b> 送达 ${result.targeted} 枚活签，应答 <b>${result.responded}</b> 次。`,
  );
  renderLive();
  renderPrintRefs();
  renderStats();
  return result;
}

function duplicateLastEvent() {
  if (!state.lastEventId) {
    log('warn', '重复投递', '还没有派发过事件，先点“发一次改版事件”。');
    return null;
  }
  const result = state.hub.dispatchRevision({ eventId: state.lastEventId, note: '重复投递同一事件' });
  state.lastEventAnswers = result.responded;
  log(
    result.responded === 0 ? 'ok' : 'warn',
    '重复投递',
    `事件 <b>${state.lastEventId}</b> 再次送达 ${result.targeted} 枚，新增应答 <b>${result.responded}</b> 次（应为 0）。`,
  );
  renderLive();
  renderPrintRefs();
  renderStats();
  return result;
}

function closeBatch({ silent = false } = {}) {
  const closed = state.hub.closeBatch();
  state.retired.push(...closed);
  if (els.keepRefs.checked) {
    state.printRefs.push(...closed);
  }
  if (!silent) {
    log(
      'old',
      '关闭批次',
      `第 ${closed[0] ? closed[0].round : state.round} 轮 ${closed.length} 枚校签已撤签并摘除改版监听；打印窗口${els.keepRefs.checked ? '继续持有' : '未持有'}旧引用。`,
    );
  }
  renderLive();
  renderPrintRefs();
  renderStats();
  return closed;
}

function nextRound() {
  if (state.hub.liveCount > 0) closeBatch({ silent: true });
  const badges = installRound(state.round + 1);
  log('info', '换入新签', `第 ${state.round} 轮换入 ${badges.length} 枚同名新签（对象与 id 均不同）。`);
  renderLive();
  renderPrintRefs();
  renderStats();
  return badges;
}

function deliverDelayed() {
  // 设备补送可以打到任何仍然被引用的旧对象上；只有活签会应答。
  const recipients = state.printRefs.slice();
  if (recipients.length === 0) {
    log('warn', '设备补送', '没有打印窗口持有的旧引用可补送。先“关闭本批校签”。');
    return null;
  }
  const detail = { eventId: `delay-${Date.now().toString(36)}`, note: '设备延迟补送' };
  const result = state.hub.deliverDelayed(recipients, detail);
  log(
    result.responded === 0 ? 'ok' : 'old',
    '设备补送',
    `向 ${result.targeted} 个旧引用补送事件 <b>${detail.eventId}</b>；旧签收到 ${result.delivered} 次，应答 <b>${result.responded}</b> 次（应为 0）。`,
  );
  // 若旧签误应答，显式标红。
  const leaked = recipients.filter((badge) => badge.answerLog.some((a) => a.eventId === detail.eventId));
  if (leaked.length > 0) {
    log('old', '异常', `有 ${leaked.length} 枚已撤签旧签进入了改版回调。`);
  }
  renderPrintRefs();
  renderStats();
  return result;
}

function reset() {
  state.hub.closeBatch();
  state.hub = createHub();
  state.printRefs = [];
  state.retired = [];
  state.round = 0;
  state.lastEventId = null;
  state.lastEventAnswers = 0;
  installRound(1);
  els.log.replaceChildren();
  log('info', '重置', '已回到第 1 轮，17 枚活签，打印窗口无旧引用。');
  renderLive();
  renderPrintRefs();
  renderStats();
}

/* ---------- 绑定 ---------- */

els.btnRevision.addEventListener('click', dispatchRevision);
els.btnDuplicate.addEventListener('click', duplicateLastEvent);
els.btnClose.addEventListener('click', () => closeBatch());
els.btnNext.addEventListener('click', nextRound);
els.btnDelayed.addEventListener('click', deliverDelayed);
els.btnReset.addEventListener('click', reset);
els.btnClearLog.addEventListener('click', () => els.log.replaceChildren());

// 订阅 hub 的 answer 事件，作为对 onAnswer 之外的第二条观察路径。
state.hub = createHub();
state.hub.addEventListener(ANSWER_EVENT, () => {
  // 渲染已由 onAnswer 处理；此处保留为外部可观察钩子。
});

installRound(1);
log('info', '初始化', `第 1 轮已挂载 ${BADGE_NAME} × ${BATCH_SIZE}。`);
renderLive();
renderPrintRefs();
renderStats();

// 供自检页与调试使用。
window.__badgeApp = {
  state,
  dispatchRevision,
  duplicateLastEvent,
  closeBatch,
  nextRound,
  deliverDelayed,
  reset,
  renderLive,
  renderPrintRefs,
  renderStats,
  getHub: () => state.hub,
  ready: true,
};
