/**
 * 测试运行器（无第三方依赖，Node >= 16 直接可跑）：
 *   node test/run-tests.mjs
 *
 * 覆盖题面要求：
 *  - 32 个分面一起切换时计数按原分面顺序齐全；
 *  - 任一时刻不超过 4 个在途请求；
 *  - 慢分面不能把已空闲的槽留到整组结束（长响应未结束时开始后续短分面）；
 *  - 超过并发额度会占用紧急读通道（监控指标有效性，对照组验证）。
 */
import assert from 'node:assert/strict';
import { runFacetBatch, DEFAULT_CONCURRENCY } from '../src/scheduler.js';
import { createMockBackend, defaultLatencyReplay, syntheticCount } from '../src/mockBackend.js';

// ---------- 极简测试框架 ----------
const tests = [];
const test = (name, fn) => tests.push({ name, fn });

/** 手动控制的 Promise，用于精确重放“不等长响应”。 */
function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

/** 让已排队的微任务/即时宏任务跑完一轮。 */
const flush = () => new Promise((r) => setTimeout(r, 0));

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ---------- 正常条件 ----------

test('正常：32 个分面一起切换，计数按原分面顺序齐全', async () => {
  // 不等长响应重放：完成顺序与派发顺序明显不同
  const latencies = defaultLatencyReplay(32);
  const backend = createMockBackend({ latencies, normalSlots: 4 });
  const tasks = Array.from({ length: 32 }, (_, i) => () => backend.fetchCount(i, 'all'));

  const { results } = await runFacetBatch(tasks, 4);

  assert.equal(results.length, 32);
  results.forEach((r, i) => {
    assert.equal(r.status, 'fulfilled', `分面 ${i} 应成功`);
    assert.equal(r.value, syntheticCount(i, 'all'), `分面 ${i} 的计数应落在原下标`);
  });
});

test('正常：任一时刻不超过 4 个在途请求（32 个一起切换）', async () => {
  let current = 0;
  let peak = 0;
  const tasks = Array.from({ length: 32 }, (_, i) => async () => {
    current += 1;
    if (current > peak) peak = current;
    await sleep(5 + (i % 5)); // 不等长
    current -= 1;
    return i;
  });

  const { maxInFlight } = await runFacetBatch(tasks, DEFAULT_CONCURRENCY);

  assert.ok(peak <= 4, `任务侧观测峰值 ${peak} 应 ≤ 4`);
  assert.equal(peak, 4, '32 个任务应打满 4 个槽位');
  assert.equal(maxInFlight, 4, '调度器上报峰值应为 4');
});

test('正常：慢分面不能把已空闲的槽留到整组结束（长响应未结束时开始后续短分面）', async () => {
  const slow = deferred();
  const started = [];
  const tasks = [
    () => { started.push(0); return slow.promise; }, // 慢分面：手动控制结束
    ...Array.from({ length: 7 }, (_, k) => () => {
      started.push(k + 1);
      return Promise.resolve(k + 1); // 短分面：立即完成
    }),
  ];

  const batch = runFacetBatch(tasks, 4);
  await flush();

  // 慢分面（下标 0）仍未结束，但它占不到已空出的 3 个槽：后续短分面必须已经开始
  assert.deepEqual(started, [0, 1, 2, 3, 4, 5, 6, 7],
    '长响应未结束时，后续短分面必须已经开始，槽位不得空闲到整组结束');

  slow.resolve('slow-done');
  const { results } = await batch;
  assert.equal(results[0].value, 'slow-done');
  assert.equal(results.length, 8);
  assert.ok(results.every((r) => r.status === 'fulfilled'));
});

test('正常：真实计时重放下，慢分面在途期间短分面持续补位', async () => {
  const events = [];
  const tasks = Array.from({ length: 8 }, (_, i) => async () => {
    events.push({ type: 'start', i });
    await sleep(i === 0 ? 150 : 5); // 分面 0 是慢分面
    events.push({ type: 'end', i });
    return i;
  });

  await runFacetBatch(tasks, 4);
  const slowEnd = events.findIndex((e) => e.type === 'end' && e.i === 0);
  const lateStarts = events.filter((e) => e.type === 'start' && e.i >= 4);
  assert.ok(lateStarts.length > 0, '应有后续分面被派发');
  for (const s of lateStarts) {
    const idx = events.indexOf(s);
    assert.ok(idx < slowEnd, `分面 ${s.i} 应在慢分面 0 结束前开始`);
  }
});

test('正常：单个分面失败不影响其余分面，结果仍按原顺序齐全', async () => {
  const tasks = Array.from({ length: 6 }, (_, i) => () =>
    i === 2 ? Promise.reject(new Error('facet-2 failed')) : Promise.resolve(i * 10));

  const { results } = await runFacetBatch(tasks, 4);

  assert.equal(results.length, 6);
  assert.equal(results[2].status, 'rejected');
  assert.equal(results[2].reason.message, 'facet-2 failed');
  [0, 1, 3, 4, 5].forEach((i) => {
    assert.equal(results[i].status, 'fulfilled');
    assert.equal(results[i].value, i * 10);
  });
});

// ---------- 边界条件 ----------

test('边界：0 个分面时立即完成，结果为空', async () => {
  const { results, maxInFlight } = await runFacetBatch([], 4);
  assert.deepEqual(results, []);
  assert.equal(maxInFlight, 0);
});

test('边界：1 个分面时峰值在途为 1', async () => {
  const { results, maxInFlight } = await runFacetBatch([() => Promise.resolve(42)], 4);
  assert.deepEqual(results, [{ status: 'fulfilled', value: 42 }]);
  assert.equal(maxInFlight, 1);
});

test('边界：分面数小于并发上限（3 < 4）时峰值不超过分面数', async () => {
  const tasks = Array.from({ length: 3 }, (_, i) => async () => { await sleep(10); return i; });
  const { results, maxInFlight } = await runFacetBatch(tasks, 4);
  assert.equal(results.length, 3);
  assert.equal(maxInFlight, 3);
});

test('边界：分面数恰好等于并发上限（4 = 4）', async () => {
  const tasks = Array.from({ length: 4 }, (_, i) => async () => { await sleep(10); return i; });
  const { results, maxInFlight } = await runFacetBatch(tasks, 4);
  assert.equal(results.length, 4);
  assert.equal(maxInFlight, 4);
  assert.ok(results.every((r, i) => r.value === i));
});

test('边界：33 个分面（非 4 的整数倍）仍不超过 4 在途且顺序齐全', async () => {
  let current = 0, peak = 0;
  const tasks = Array.from({ length: 33 }, (_, i) => async () => {
    current += 1;
    if (current > peak) peak = current;
    await sleep(3);
    current -= 1;
    return i;
  });
  const { results, maxInFlight } = await runFacetBatch(tasks, 4);
  assert.equal(results.length, 33);
  assert.ok(peak <= 4 && maxInFlight <= 4);
  results.forEach((r, i) => assert.equal(r.value, i));
});

test('边界：并发上限为 1 时退化为严格串行', async () => {
  const order = [];
  const tasks = Array.from({ length: 5 }, (_, i) => async () => {
    order.push(`start-${i}`);
    await sleep(2);
    order.push(`end-${i}`);
    return i;
  });
  const { maxInFlight } = await runFacetBatch(tasks, 1);
  assert.equal(maxInFlight, 1);
  assert.deepEqual(order, [
    'start-0', 'end-0', 'start-1', 'end-1', 'start-2',
    'end-2', 'start-3', 'end-3', 'start-4', 'end-4',
  ]);
});

test('边界：非法并发上限被拒绝', async () => {
  await assert.rejects(() => runFacetBatch([() => Promise.resolve(1)], 0), RangeError);
  await assert.rejects(() => runFacetBatch([() => Promise.resolve(1)], -1), RangeError);
  await assert.rejects(() => runFacetBatch([() => Promise.resolve(1)], 2.5), RangeError);
});

// ---------- 与模拟后端联动的可观测性 ----------

test('联动：经调度器访问模拟后端，紧急读通道占用为 0、后端观测峰值 ≤ 4', async () => {
  const backend = createMockBackend({ latencies: defaultLatencyReplay(32), normalSlots: 4 });
  const tasks = Array.from({ length: 32 }, (_, i) => () => backend.fetchCount(i, 'promo'));
  await runFacetBatch(tasks, 4);
  const s = backend.stats();
  assert.equal(s.emergencyUses, 0, '调度得当时不应占用紧急读通道');
  assert.ok(s.peak <= 4, `后端观测峰值 ${s.peak} 应 ≤ 4`);
  assert.equal(s.inFlight, 0, '批次结束后不应有残留在途请求');
});

test('联动（对照）：绕过调度器直接并发 32 个，会占用紧急读通道', async () => {
  const backend = createMockBackend({ latencies: defaultLatencyReplay(32), normalSlots: 4 });
  await Promise.all(Array.from({ length: 32 }, (_, i) => backend.fetchCount(i, 'all')));
  const s = backend.stats();
  assert.ok(s.peak > 4, '对照组应超过 4 个在途');
  assert.ok(s.emergencyUses > 0, '对照组应占用紧急读通道（证明监控指标有效）');
});

// ---------- 运行 ----------
let passed = 0;
let failed = 0;
for (const { name, fn } of tests) {
  try {
    await fn();
    passed += 1;
    console.log(`ok   ${name}`);
  } catch (err) {
    failed += 1;
    console.error(`FAIL ${name}`);
    console.error(err && err.stack ? err.stack : err);
  }
}
console.log(`\n${passed} passed, ${failed} failed, ${tests.length} total`);
process.exit(failed === 0 ? 0 : 1);
