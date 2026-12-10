import test from 'node:test';
import assert from 'node:assert/strict';
import { PageStore, StaleVolumeError, RequestRangeError } from '../public/page-store.js';
import { buildPage, expectedSlice, verifyPage, PAGE_SIZE, PAGE_COUNT } from '../public/page-bytes.js';

const WINDOWS = [
  { start: 1024, end: 3072, label: '预览层' },
  { start: 2048, end: 4096, label: '放大镜' },
  { start: 1024, end: 2048, label: '缩略条' },
];

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** 内存里的合成远端：按页号返回整页，可注入每页延迟，可被 signal 中止。 */
function makeFetch({ delays = {}, honorAbort = true, volume = () => 'A' } = {}) {
  const calls = [];
  const fetchPage = async (pageNo, signal) => {
    const vol = typeof volume === 'function' ? volume() : volume;
    calls.push(pageNo);
    const wait = delays[pageNo] ?? 0;
    if (wait > 0) {
      await new Promise((resolve, reject) => {
        const timer = setTimeout(resolve, wait);
        if (honorAbort && signal) {
          signal.addEventListener('abort', () => {
            clearTimeout(timer);
            reject(Object.assign(new Error('aborted'), { name: 'AbortError' }));
          }, { once: true });
        }
      });
    }
    if (honorAbort && signal?.aborted) throw Object.assign(new Error('aborted'), { name: 'AbortError' });
    return buildPage(vol, pageNo);
  };
  return { fetchPage, calls };
}

function assertBytesEqual(actual, expected, label = '') {
  assert.equal(actual.byteLength, expected.byteLength, `${label} 长度`);
  for (let i = 0; i < expected.byteLength; i += 1) {
    if (actual[i] !== expected[i]) {
      assert.fail(`${label} 第 ${i} 字节不符：${actual[i]} != ${expected[i]}`);
    }
  }
}

test('page-bytes：同卷同页字节稳定，换卷必不同', () => {
  const a1 = buildPage('A', 1);
  const a1b = buildPage('A', 1);
  const b1 = buildPage('B', 1);
  assertBytesEqual(a1, a1b);
  assert.equal(a1.byteLength, PAGE_SIZE);
  assert.notDeepEqual(Array.from(a1), Array.from(b1));
  const check = verifyPage(a1, { volumeId: 'A', pageNo: 1 });
  assert.equal(check.ok, true);
  assert.equal(verifyPage(b1, { volumeId: 'A', pageNo: 1 }).reason, 'volume-mismatch');
  assert.equal(verifyPage(buildPage('A', 2), { volumeId: 'A', pageNo: 1 }).reason, 'page-mismatch');
});

test('page-bytes：expectedSlice 跨页拼接，边界页正确', () => {
  const slice = expectedSlice('A', 1024, 3072);
  const p1 = buildPage('A', 1);
  const p2 = buildPage('A', 2);
  assertBytesEqual(slice.subarray(0, PAGE_SIZE), p1);
  assertBytesEqual(slice.subarray(PAGE_SIZE), p2);
  // 非整页对齐
  const partial = expectedSlice('A', 1500, 2600);
  assert.equal(partial.byteLength, 1100);
  assertBytesEqual(partial.subarray(0, 548), p1.subarray(476));
});

test('三处读窗：只取第 1、2、3 页，正文合计 3072 字节，结果原样', async () => {
  const { fetchPage, calls } = makeFetch();
  const store = new PageStore({ fetchPage, verifyPage: verifyPage });
  store.open('A');

  const results = await Promise.all(WINDOWS.map((w) => store.read(w.start, w.end, w.label)));

  assert.deepEqual(calls, [1, 2, 3], `网络取页应为页 1、2、3，实际 ${calls}`);
  assert.equal(store.stats.networkBodyBytes, 3072);
  assert.equal(store.stats.networkFetches, 3);
  assert.equal(store.stats.duplicateJoins + store.stats.cacheHits, 2, '页 1、页 2 各被合并一次');

  for (const [i, result] of results.entries()) {
    const w = WINDOWS[i];
    assert.equal(result.requestIndex, i);
    assert.equal(result.start, w.start);
    assert.equal(result.end, w.end);
    assert.equal(result.volumeId, 'A');
    assert.equal(result.bytes.byteLength, w.end - w.start);
    assertBytesEqual(result.bytes, expectedSlice('A', w.start, w.end), `${w.label}`);
  }
  // 三处视图各自完整（2048 + 2048 + 1024），但重叠部分只传一次：
  // 三个区间的并集 [1024,4096) 恰为 3072 字节，就是本轮真正需要的正文。
  assert.equal(results.reduce((s, r) => s + r.bytes.byteLength, 0), 5120, '三处视图各自的字节数之和');
  const unionStart = Math.min(...WINDOWS.map((w) => w.start));
  const unionEnd = Math.max(...WINDOWS.map((w) => w.end));
  assert.equal(unionEnd - unionStart, 3072, '三处区间的并集');
  assert.equal(store.stats.networkBodyBytes, unionEnd - unionStart, '网络正文 = 并集大小');
});

test('回包次序打乱：按 requestIndex 仍还原成原请求次序', async () => {
  // 放大镜（页 2、3）先到，预览层与缩略条都卡在页 1，最后到。
  const delays = { 1: 50, 2: 1, 3: 1 };
  const { fetchPage } = makeFetch({ delays });
  const store = new PageStore({ fetchPage, verifyPage: verifyPage });
  store.open('A');

  // 同一拍发出三处请求。
  const promises = WINDOWS.map((w) => store.read(w.start, w.end, w.label));
  const arrivals = [];
  promises.forEach((p) => p.then((r) => arrivals.push(r)))
  const results = await Promise.all(promises);
  await sleep(0);

  // 回包次序确实不是 0,1,2（被延迟真实地打乱）。
  const arrivalBySettled = arrivals.slice().sort((a, b) => a.settledIndex - b.settledIndex);
  assert.notDeepEqual(arrivalBySettled.map((r) => r.requestIndex), [0, 1, 2], '延迟应让回包次序改变');
  assert.equal(arrivalBySettled[0].requestIndex, 1, '最先回包的应是放大镜');

  const assembled = results.slice().sort((a, b) => a.requestIndex - b.requestIndex);
  assert.deepEqual(assembled.map((r) => r.requestIndex), [0, 1, 2]);
  assert.deepEqual(assembled.map((r) => [r.start, r.end]), WINDOWS.map((w) => [w.start, w.end]));
  for (const [i, r] of assembled.entries()) {
    assertBytesEqual(r.bytes, expectedSlice('A', WINDOWS[i].start, WINDOWS[i].end), `装配位 ${i}`);
  }
  assert.equal(store.stats.networkBodyBytes, 3072);
  assert.equal(store.stats.networkFetches, 3);
});

test('换卷后旧代结果作废，不得混用旧内容', async () => {
  let served = 'A';
  const { fetchPage, calls } = makeFetch({ delays: { 1: 30, 2: 20, 3: 10 }, volume: () => served });
  const store = new PageStore({ fetchPage, verifyPage: verifyPage });
  store.open('A');

  const oldReads = WINDOWS.map((w) => store.read(w.start, w.end, w.label));
  const oldSettled = Promise.allSettled(oldReads);
  await sleep(5);
  served = 'B';
  store.open('B');
  const newReads = WINDOWS.map((w) => store.read(w.start, w.end, w.label));

  const settledOld = await oldSettled;
  assert.equal(settledOld.every((s) => s.status === 'rejected'), true, '旧代请求应全部作废');
  assert.ok(settledOld.every((s) => s.reason instanceof StaleVolumeError));

  const newResults = await Promise.all(newReads);
  for (const [i, r] of newResults.entries()) {
    assert.equal(r.volumeId, 'B');
    assert.equal(r.generation, 2);
    assertBytesEqual(r.bytes, expectedSlice('B', WINDOWS[i].start, WINDOWS[i].end), '新卷内容');
    // 与旧卷同区间的字节必须不同
    assert.notDeepEqual(Array.from(r.bytes), Array.from(expectedSlice('A', WINDOWS[i].start, WINDOWS[i].end)));
  }
  assert.equal(store.stats.networkBodyBytes, 3072, '新代的去重统计从头计算');
});

test('换卷后旧缓存不参与：新代重新取页（即使页号相同）', async () => {
  let mode = 'A';
  const calls = [];
  const fetchPage = async (pageNo) => {
    calls.push(`${mode}:${pageNo}`);
    return buildPage(mode, pageNo);
  };
  const store = new PageStore({ fetchPage, verifyPage });
  store.open('A');
  await store.read(1024, 2048, 'strip');
  assert.equal(store.cache.has(1), true);

  mode = 'B';
  store.open('B');
  assert.equal(store.cache.size, 0, '换卷清空缓存');
  const r = await store.read(1024, 2048, 'strip');
  assert.equal(r.volumeId, 'B');
  assertBytesEqual(r.bytes, expectedSlice('B', 1024, 2048));
  assert.deepEqual(calls, ['A:1', 'B:1']);
});

test('输入边界：空区间、反向区间、非整数被拒', async () => {
  const store = new PageStore({ fetchPage: async (p) => buildPage('A', p) });
  store.open('A');
  await assert.rejects(() => store.read(5, 5), RequestRangeError);
  await assert.rejects(() => store.read(10, 4), RequestRangeError);
  await assert.rejects(() => store.read(1.5, 3), RequestRangeError);
  await assert.rejects(() => store.read(-1, 100), RequestRangeError);
});

test('未开卷时读取即拒绝', async () => {
  const store = new PageStore({ fetchPage: async (p) => buildPage('A', p) });
  await assert.rejects(() => store.read(0, 1024), StaleVolumeError);
});

test('末页边界：整卷最后一页可读，页号不越界', async () => {
  const store = new PageStore({ fetchPage: async (p) => buildPage('A', p), verifyPage });
  store.open('A');
  const last = (PAGE_COUNT - 1) * PAGE_SIZE;
  const r = await store.read(last, last + PAGE_SIZE);
  assert.equal(r.pages.length, 1);
  assert.equal(r.pages[0], PAGE_COUNT - 1);
  assertBytesEqual(r.bytes, expectedSlice('A', last, last + PAGE_SIZE));
});

test('校验拦截：远端返回错卷字节时抛出，不进入缓存', async () => {
  const store = new PageStore({
    fetchPage: async (p) => buildPage('B', p),
    verifyPage,
  });
  store.open('A');
  await assert.rejects(() => store.read(1024, 2048), /校验失败|volume-mismatch/);
  assert.equal(store.cache.size, 0);
});

test('缓冲不被外部改写：返回的字节是副本', async () => {
  const page = buildPage('A', 1);
  const store = new PageStore({ fetchPage: async () => page, verifyPage });
  store.open('A');
  const first = await store.read(1024, 2048);
  const snapshot = expectedSlice('A', 1024, 2048);
  page.fill(0xff); // 上游若复用缓冲区，也不应影响已缓存的页
  const second = await store.read(1024, 2048);
  assertBytesEqual(second.bytes, snapshot);
  assertBytesEqual(first.bytes, snapshot);
});
