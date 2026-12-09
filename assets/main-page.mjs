/*
 * main-page.mjs —— 主校样页（仅 DOM 接线，协议逻辑都在 core.mjs / editor-core.mjs）
 *
 * 编辑期间不写 localStorage：输入只进内存，副页因此收不到任何存储事件。
 * 点“确认”时才按差异写标记，最后写确认结束标记。
 */

import { createEditorCore } from './editor-core.mjs';
import { classifyStorageEvent, normalizeMarker, readCommitted, readConfirmRecord } from './core.mjs';

const els = {
  a: document.querySelector('#marker-a'),
  b: document.querySelector('#marker-b'),
  aState: document.querySelector('#marker-a-state'),
  bState: document.querySelector('#marker-b-state'),
  round: document.querySelector('#round-label'),
  writes: document.querySelector('#write-label'),
  editCount: document.querySelector('#edit-label'),
  lastCommit: document.querySelector('#last-commit'),
  log: document.querySelector('#round-log'),
  confirm: document.querySelector('#confirm'),
  clearDraft: document.querySelector('#clear-draft'),
  fillSample: document.querySelector('#fill-sample'),
  shuffleSample: document.querySelector('#shuffle-sample'),
  confirmNote: document.querySelector('#confirm-note'),
};

const storage = window.localStorage;
const core = createEditorCore({
  storage,
  txIdFactory: () => crypto.randomUUID(),
});

const rounds = [];

function describe(value) {
  return value === null ? '（缺席）' : value;
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch]);
}

function describeHtml(value) {
  return value === null ? '<span class="badge absent">缺席</span>' : `<code>${escapeHtml(value)}</code>`;
}

/** 标记行状态：草稿是否与已确认值一致。 */
function fieldState(draft, committed, el) {
  const dirty = normalizeMarker(draft) !== committed;
  el.classList.toggle('dirty', dirty);
  if (dirty) return `草稿未确认（仅内存）· 已确认：${describe(committed)}`;
  return `已确认：${describe(committed)}`;
}

function render() {
  const snap = core.snapshot();
  const committed = readCommitted(storage);
  const record = readConfirmRecord(storage);
  els.round.textContent = `第 ${snap.nextRound} 轮待确认`;
  els.writes.textContent = snap.lastCommit
    ? `上一轮写入值 ${snap.lastCommit.valueWrites} 次 + 确认标记 1 次 · 累计值写入 ${snap.counters.valueWrites} 次 / 确认标记 ${snap.counters.markerWrites} 次`
    : '尚未写入 · 累计值写入 0 次 / 确认标记 0 次';
  els.editCount.textContent = `本轮编辑 ${snap.counters.editsThisRound} 次 · 累计 ${snap.counters.editsTotal} 次`;
  els.aState.textContent = fieldState(snap.draft.a, committed.a, els.aState);
  els.bState.textContent = fieldState(snap.draft.b, committed.b, els.bState);
  els.lastCommit.textContent = snap.lastCommit
    ? `上一轮（第 ${snap.lastCommit.round} 轮）改动 ${snap.lastCommit.valueWrites} 个标记：${
        snap.lastCommit.valueWrites === 0 ? '无变化' : snap.lastCommit.ops.map((op) => `${op.key}=${describe(op.value)}`).join('，')
      }`
    : '尚未确认任何一轮';
  els.confirmNote.textContent = record ? `已发布：第 ${record.round} 轮，${new Date(record.at).toLocaleTimeString()}` : '尚未发布任何一轮';
}

function renderLog() {
  if (rounds.length === 0) {
    els.log.innerHTML = '<p class="empty">（还没有确认记录）</p>';
    return;
  }
  const rows = rounds
    .map(
      (r) =>
        `<tr><td>第 ${r.round} 轮</td><td>${r.edits}</td><td>${r.valueWrites}</td>` +
        `<td>${describeHtml(r.final.a)}</td><td>${describeHtml(r.final.b)}</td><td><code>${r.txId.slice(0, 8)}…</code></td></tr>`,
    )
    .join('');
  els.log.innerHTML = `<table><thead><tr><th>轮次</th><th>编辑次数</th><th>值写入</th><th>A 最终值</th><th>B 最终值</th><th>事务</th></tr></thead><tbody>${rows}</tbody></table>`;
}

function bind(field, input) {
  input.addEventListener('input', () => {
    core.setDraft(field, input.value);
    render();
  });
}

bind('a', els.a);
bind('b', els.b);

els.clearDraft.addEventListener('click', () => {
  core.clearDraft();
  els.a.value = '';
  els.b.value = '';
  render();
});

els.fillSample.addEventListener('click', () => {
  els.a.value = '校样批注：标题字号偏小';
  els.b.value = '校样批注：图注与正文间距不一致';
  core.setDraft('a', els.a.value);
  core.setDraft('b', els.b.value);
  render();
});

let sampleSeed = 1;
els.shuffleSample.addEventListener('click', () => {
  // 模拟一轮里二三十次交错改动：只改内存草稿，不产生任何存储写入。
  sampleSeed = (sampleSeed * 48271) % 2147483647;
  const a = `批注A-${sampleSeed % 97}`;
  const b = `批注B-${(sampleSeed >> 3) % 89}`;
  els.a.value = a;
  els.b.value = b;
  core.setDraft('a', a);
  core.setDraft('b', b);
  render();
});

els.confirm.addEventListener('click', () => {
  const result = core.confirm();
  const committed = readCommitted(storage);
  rounds.push({
    round: result.round,
    edits: result.edits,
    valueWrites: result.valueWrites,
    txId: result.record.txId,
    final: { a: committed.a, b: committed.b },
  });
  render();
  renderLog();
});

// 其它窗口改动共享存储（例如另一个主校样页窗口）时同步界面，但不动自己的草稿。
window.addEventListener('storage', (event) => {
  if (classifyStorageEvent(event) === 'value' || classifyStorageEvent(event) === 'confirm') {
    render();
    renderLog();
  }
});

render();
renderLog();
