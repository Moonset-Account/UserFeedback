/*
 * editor-core.mjs —— 主校样页的编辑模型（无 DOM，可被 Node 测试与浏览器共用）
 *
 * 编辑只改内存中的 draft，不触碰 localStorage；
 * 只有 confirm() 才会按差异写入共享存储，并追加确认结束标记。
 */

import {
  commitRound,
  makeTxId,
  normalizeMarker,
  readCommitted,
  readConfirmRecord,
} from './core.mjs';

export function createEditorCore({ storage, clock = () => Date.now(), txIdFactory } = {}) {
  if (!storage) throw new TypeError('createEditorCore 需要 storage');

  const draft = { a: '', b: '' };
  const counters = {
    editsThisRound: 0,
    editsTotal: 0,
    valueWrites: 0,
    markerWrites: 0,
  };
  let committed = readCommitted(storage);
  let lastCommit = null;

  function setDraft(field, text) {
    if (field !== 'a' && field !== 'b') throw new TypeError(`未知标记: ${field}`);
    const value = typeof text === 'string' ? text : String(text ?? '');
    if (draft[field] === value) return false;
    draft[field] = value;
    counters.editsThisRound += 1;
    counters.editsTotal += 1;
    return true;
  }

  function clearDraft() {
    let changed = false;
    if (draft.a !== '') changed = setDraft('a', '') || changed;
    if (draft.b !== '') changed = setDraft('b', '') || changed;
    return changed;
  }

  function confirm() {
    const next = { a: normalizeMarker(draft.a), b: normalizeMarker(draft.b) };
    committed = readCommitted(storage);
    const previous = readConfirmRecord(storage);
    const round = previous ? previous.round + 1 : 1;
    const result = commitRound({
      storage,
      committed,
      next,
      round,
      clock,
      txId: txIdFactory ? txIdFactory() : makeTxId(),
    });
    counters.valueWrites += result.valueWrites;
    counters.markerWrites += result.markerWrites;
    const edits = counters.editsThisRound;
    counters.editsThisRound = 0;
    committed = next;
    lastCommit = {
      ...result.record,
      edits,
      ops: result.ops.map((op) => ({ key: op.key, value: op.value })),
    };
    return {
      round,
      ops: result.ops,
      record: result.record,
      valueWrites: result.valueWrites,
      markerWrites: result.markerWrites,
      edits,
    };
  }

  function snapshot() {
    const record = readConfirmRecord(storage);
    return {
      draft: { ...draft },
      committed: { ...committed },
      lastRound: record ? record.round : 0,
      nextRound: (record ? record.round : 0) + 1,
      counters: { ...counters },
      lastCommit: lastCommit ? { ...lastCommit, ops: lastCommit.ops.map((op) => ({ ...op })) } : null,
    };
  }

  return { setDraft, clearDraft, confirm, snapshot };
}
