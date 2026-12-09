/*
 * side-page.mjs —— 副页：监听 storage 事件，只展示“每轮确认后的 A/B 最终值”
 */

import { createSideCore } from './side-core.mjs';

const els = {
  rounds: document.querySelector('#round-list'),
  liveA: document.querySelector('#live-a'),
  liveB: document.querySelector('#live-b'),
  summary: document.querySelector('#event-summary'),
  pending: document.querySelector('#pending-count'),
  clear: document.querySelector('#clear-view'),
};

const storage = window.localStorage;
const core = createSideCore({ storage });

function describe(value) {
  return value === null ? '<span class="badge absent">缺席</span>' : `<code>${escapeHtml(value)}</code>`;
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch]);
}

function render() {
  const snap = core.snapshot();
  els.liveA.innerHTML = describe(snap.live.a);
  els.liveB.innerHTML = describe(snap.live.b);
  els.summary.textContent = `已收到值变更事件 ${snap.totalValueEvents} 个 · 已归档确认 ${snap.totalConfirmEvents} 轮`;
  els.pending.textContent = snap.pendingValueEvents === 0 ? '当前没有待归档的值事件' : `待归档值事件 ${snap.pendingValueEvents} 个（等待确认结束标记）`;

  if (snap.rounds.length === 0) {
    els.rounds.innerHTML = '<p class="empty">（还没有确认归档）</p>';
    return;
  }

  const rows = snap.rounds
    .map(
      (r) =>
        `<tr>` +
        `<td><strong>第 ${r.round} 轮</strong></td>` +
        `<td>${describe(r.final.a)}</td>` +
        `<td>${describe(r.final.b)}</td>` +
        `<td>${r.valueEvents}</td>` +
        `<td><code>${escapeHtml(r.txId.slice(0, 8))}…</code></td>` +
        `<td>${new Date(r.at).toLocaleTimeString()}</td>` +
        `</tr>`,
    )
    .join('');
  els.rounds.innerHTML =
    `<table><thead><tr><th>确认轮次</th><th>A 最终值</th><th>B 最终值</th><th>本轮值事件</th><th>事务</th><th>时刻</th></tr></thead>` +
    `<tbody>${rows}</tbody></table>`;
}

window.addEventListener('storage', (event) => {
  // key === null 表示 clear()，与本场景无关；只按协议处理值/确认事件。
  const archived = core.handleEvent(event);
  render();
  if (archived) {
    document.title = `副页 · 已归档第 ${archived.round} 轮`;
  }
});

els.clear.addEventListener('click', () => {
  // 只清空本页视图与计数，不触碰共享存储。
  core.resetView();
  render();
});

// 页面打开时同步当前存储，但不伪造轮次。
core.resync();
render();
