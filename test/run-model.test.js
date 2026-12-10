import test from 'node:test';
import assert from 'node:assert/strict';
import { WINDOWS, createRun, settleEntry, finalizeRun, orderingOf } from '../public/run-model.js';
import { PageStore } from '../public/page-store.js';
import { buildPage, expectedSlice, verifyPage } from '../public/page-bytes.js';

function fakeResult(index, volumeId, generation, settledIndex, bytes) {
  const w = WINDOWS[index];
  return {
    requestIndex: index,
    settledIndex,
    volumeId,
    generation,
    start: w.start,
    end: w.end,
    bytes,
  };
}

test('run-model：回包先后任意，装配仍按原请求序', () => {
  const run = createRun({ token: 1, volume: 'A', generation: 1 });
  const bytes0 = expectedSlice('A', 1024, 3072);
  const bytes1 = expectedSlice('A', 2048, 4096);
  const bytes2 = expectedSlice('A', 1024, 2048);
  // 故意乱序到达：放大镜 → 缩略条 → 预览层
  assert.equal(settleEntry(run, 1, fakeResult(1, 'A', 1, 0, bytes1)), 'done');
  assert.equal(settleEntry(run, 2, fakeResult(2, 'A', 1, 1, bytes2)), 'done');
  assert.equal(settleEntry(run, 0, fakeResult(0, 'A', 1, 2, bytes0)), 'done');

  const summary = finalizeRun(run, (r) => expectedSlice(r.volumeId, r.start, r.end));
  assert.equal(summary.doneCount, 3);
  assert.equal(summary.mismatchedCount, 0);
  assert.equal(run.mismatches, 0);
  assert.equal(run.orderOk, true);
  assert.deepEqual(run.assembled.map((r) => r.requestIndex), [0, 1, 2]);
  assert.deepEqual(orderingOf(run).arrival, [1, 2, 0]);
});

test('run-model：旧代回包被判作废，不进装配', () => {
  const run = createRun({ token: 2, volume: 'B', generation: 2 });
  assert.equal(settleEntry(run, 0, fakeResult(0, 'A', 1, 0, expectedSlice('A', 1024, 3072))), 'stale');
  assert.equal(settleEntry(run, 1, fakeResult(1, 'B', 2, 1, expectedSlice('B', 2048, 4096))), 'done');
  assert.equal(settleEntry(run, 2, fakeResult(2, 'B', 2, 2, expectedSlice('B', 1024, 2048))), 'done');

  const summary = finalizeRun(run, (r) => expectedSlice(r.volumeId, r.start, r.end));
  assert.equal(summary.staleCount, 1);
  assert.equal(run.assembled.length, 2);
  assert.equal(run.orderOk, false, '缺一个控件就不算完整装配');
});

test('run-model：字节被替换（内容不符）会计入 mismatches', () => {
  const run = createRun({ token: 1, volume: 'A', generation: 1 });
  const wrong = expectedSlice('A', 1024, 3072);
  wrong[0] ^= 0xff;
  settleEntry(run, 0, fakeResult(0, 'A', 1, 0, wrong));
  settleEntry(run, 1, fakeResult(1, 'A', 1, 1, expectedSlice('A', 2048, 4096)));
  settleEntry(run, 2, fakeResult(2, 'A', 1, 2, expectedSlice('A', 1024, 2048)));
  const summary = finalizeRun(run, (r) => expectedSlice(r.volumeId, r.start, r.end));
  assert.equal(summary.mismatchedCount, 0);
  assert.equal(run.mismatches, 1);
});

test('run-model 与真实 PageStore 对接：三轮不同延迟都成立', async () => {
  const delaysSeq = [
    { 1: 0, 2: 0, 3: 0 },
    { 1: 40, 2: 5, 3: 5 },
    { 1: 5, 2: 35, 3: 5 },
    { 1: 5, 2: 5, 3: 30 },
  ];
  for (const delays of delaysSeq) {
    const store = new PageStore({
      fetchPage: (p) => new Promise((resolve) => setTimeout(() => resolve(buildPage('A', p)), delays[p] ?? 0)),
      verifyPage,
    });
    store.open('A');
    const run = createRun({ token: 1, volume: 'A', generation: 1 });
    const tasks = WINDOWS.map((v) => store.read(v.start, v.end, v.name));
    tasks.forEach((t, i) => t.then((r) => settleEntry(run, i, r)));
    await Promise.all(tasks);
    await new Promise((r) => setTimeout(r, 0));
    const summary = finalizeRun(run, (r) => expectedSlice(r.volumeId, r.start, r.end));
    assert.equal(summary.doneCount, 3, `延迟 ${JSON.stringify(delays)}`);
    assert.equal(run.mismatches, 0);
    assert.equal(run.orderOk, true);
    assert.deepEqual(run.assembled.map((r) => [r.start, r.end]), WINDOWS.map((v) => [v.start, v.end]));
    assert.equal(store.stats.networkBodyBytes, 3072);
  }
});
