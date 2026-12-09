// tests/scheduler.test.js
// 分块调度器的 Node 测试：用注入的假时钟精确验证分块边界、取消语义，
// 并用真实采样负载验证“每块耗时 < 50ms”的结构性保证。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { processInChunks, processSynchronously, createYield } from '../js/scheduler.js';
import { planMarks, sampleMarkGeometry } from '../js/geometry.js';

test('假时钟：每个标记 4ms、预算 12ms → 每 3 个标记一块，块时长不超过预算+单标记', async () => {
  let t = 0;
  const now = () => t;
  const stats = [];
  const result = await processInChunks(10, {
    budgetMs: 12,
    now,
    yieldTo: async () => {},
    onChunk: (s) => stats.push(s),
    processOne: () => { t += 4; },
  });
  assert.equal(result.cancelled, false);
  assert.equal(result.processed, 10);
  assert.deepEqual(result.chunkStats.map((c) => c.items), [3, 3, 3, 1]);
  assert.deepEqual(result.chunkStats.map((c) => c.durationMs), [12, 12, 12, 4]);
  for (const c of result.chunkStats) {
    assert.ok(c.durationMs <= 12 + 4 + 1e-9, `块耗时 ${c.durationMs} 超出预算+单标记`);
  }
  assert.equal(stats.length, 3); // 最后一块不触发 onChunk（循环内只在让出时回调）
});

test('预算小于单条目耗时：每个条目独立成块，单块时长仍被记录', async () => {
  let t = 0;
  const result = await processInChunks(4, {
    budgetMs: 1,
    now: () => t,
    yieldTo: async () => {},
    processOne: () => { t += 9; },
  });
  assert.deepEqual(result.chunkStats.map((c) => c.items), [1, 1, 1, 1]);
  assert.deepEqual(result.chunkStats.map((c) => c.durationMs), [9, 9, 9, 9]);
});

test('isCancelled 在块间生效并返回 cancelled', async () => {
  let checks = 0;
  const result = await processInChunks(20, {
    budgetMs: 5,
    now: (() => { let t = 0; return () => t; })(),
    yieldTo: async () => {},
    isCancelled: () => { checks += 1; return checks > 4; },
    processOne: () => {},
  });
  assert.equal(result.cancelled, true);
  assert.ok(result.processed < 20);
});

test('processSynchronously 一次性执行全部条目并给出总耗时', () => {
  let t = 100;
  const r = processSynchronously(5, () => { t += 3; }, () => t);
  assert.equal(r.count, 5);
  assert.equal(r.durationMs, 15);
});

test('createYield 在 Node 下返回可等待函数（MessageChannel 不可用时回退 setTimeout）', async () => {
  const y = createYield();
  const before = Date.now();
  await y();
  assert.ok(Date.now() - before >= 0);
});

test('真实负载端到端：37 个标记的采样经分块后每块耗时均 < 50ms', async () => {
  const { path, marks } = planMarks(37, { originX: 110, originY: 96, scaleX: 6, scaleY: 5 });
  const timings = [];
  const result = await processInChunks(marks.length, {
    budgetMs: 12,
    processOne: (i) => {
      const t0 = performance.now();
      sampleMarkGeometry(marks[i], path);
      timings.push(performance.now() - t0);
    },
  });
  assert.equal(result.cancelled, false);
  assert.equal(result.processed, 37);
  const maxChunk = Math.max(...result.chunkStats.map((c) => c.durationMs));
  const avgMark = timings.reduce((a, b) => a + b, 0) / timings.length;
  console.log(`[scheduler] 37 标记：单标记采样均值 ${avgMark.toFixed(2)}ms，` +
    `块数 ${result.chunkStats.length}，最大块 ${maxChunk.toFixed(2)}ms（阈值 50ms）`);
  assert.ok(maxChunk < 50, `最大块 ${maxChunk.toFixed(2)}ms 已构成 >=50ms 任务`);
});
