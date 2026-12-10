import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from '../server.js';
import { PageStore } from '../public/page-store.js';
import { buildPage, expectedSlice, verifyPage, PAGE_SIZE, PAGE_COUNT, VOLUME_BYTES } from '../public/page-bytes.js';

const PORT = 4399;
const BASE = `http://127.0.0.1:${PORT}`;

let server;

test.before(async () => {
  server = createServer();
  await new Promise((resolve) => server.listen(PORT, '127.0.0.1', resolve));
});

test.after(async () => {
  await new Promise((resolve) => server.close(resolve));
});

async function fetchPage(pageNo, volume = 'A', delayMs = 0) {
  const res = await fetch(`${BASE}/api/page?volume=${volume}&page=${pageNo}&delayMs=${delayMs}`, { cache: 'no-store' });
  assert.equal(res.status, 200, `HTTP 状态`);
  assert.equal(res.headers.get('content-length'), String(PAGE_SIZE), '单页响应体正好 1024 字节');
  assert.equal(res.headers.get('x-page-volume'), volume);
  assert.equal(res.headers.get('x-page-no'), String(pageNo));
  const bytes = new Uint8Array(await res.arrayBuffer());
  assert.equal(bytes.byteLength, PAGE_SIZE);
  assertBytesEqual(bytes, buildPage(volume, pageNo), `卷 ${volume} 页 ${pageNo}`);
  return bytes;
}

function assertBytesEqual(actual, expected, label = '') {
  assert.equal(actual.byteLength, expected.byteLength, `${label} 长度`);
  for (let i = 0; i < expected.byteLength; i += 1) {
    if (actual[i] !== expected[i]) assert.fail(`${label} 第 ${i} 字节不符`);
  }
}

test('静态入口可打开：index.html 与三个脚本都能 200', async () => {
  for (const path of ['/', '/index.html', '/app.js', '/page-store.js', '/page-bytes.js', '/styles.css']) {
    const res = await fetch(`${BASE}${path}`);
    assert.equal(res.status, 200, `${path} 应可访问`);
    const body = await res.text();
    assert.ok(body.length > 0, `${path} 非空`);
  }
  const html = await (await fetch(`${BASE}/`)).text();
  assert.match(html, /<script type="module" src="\.\/app\.js">/);
  assert.match(html, /预览层/);
  assert.match(html, /放大镜/);
  assert.match(html, /缩略条/);
});

test('单页接口边界：缺参、卷号非法、页号越界、页号非数字', async () => {
  const cases = [
    ['/api/page', 400],
    ['/api/page?volume=A', 400],
    ['/api/page?volume=&page=0', 400],
    ['/api/page?volume=A%20B&page=0', 400],
    ['/api/page?volume=ABCDEFGHI&page=0', 400],
    ['/api/page?volume=A&page=-1', 400],
    ['/api/page?volume=A&page=1.5', 400],
    [`/api/page?volume=A&page=${PAGE_COUNT}`, 400],
    ['/api/page?volume=A&page=9999', 400],
  ];
  for (const [path, status] of cases) {
    const res = await fetch(`${BASE}${path}`);
    assert.equal(res.status, status, path);
    const body = await res.json();
    assert.ok(body.error, `${path} 应返回 error`);
  }
  const meta = await (await fetch(`${BASE}/api/meta`)).json();
  assert.equal(meta.pageSize, PAGE_SIZE);
  assert.equal(meta.pageCount, PAGE_COUNT);
  assert.equal(meta.volumeBytes, VOLUME_BYTES);
});

test('页号两端：0 与 63 都可取，64 不存在', async () => {
  await fetchPage(0);
  await fetchPage(PAGE_COUNT - 1);
  const res = await fetch(`${BASE}/api/page?volume=A&page=${PAGE_COUNT}`);
  assert.equal(res.status, 400);
});

test('真实 HTTP 三处读窗：只发第 1、2、3 页，正文 3072 字节，结果原样', async () => {
  const calls = [];
  const store = new PageStore({
    fetchPage: async (pageNo) => {
      calls.push(pageNo);
      const res = await fetch(`${BASE}/api/page?volume=A&page=${pageNo}&delayMs=0`, { cache: 'no-store' });
      assert.equal(res.status, 200);
      assert.equal(res.headers.get('content-length'), '1024');
      return new Uint8Array(await res.arrayBuffer());
    },
    verifyPage,
  });
  store.open('A');
  const WINDOWS = [
    { start: 1024, end: 3072, label: '预览层' },
    { start: 2048, end: 4096, label: '放大镜' },
    { start: 1024, end: 2048, label: '缩略条' },
  ];
  const results = await Promise.all(WINDOWS.map((w) => store.read(w.start, w.end, w.label)));
  assert.deepEqual(calls.slice().sort((a, b) => a - b), [1, 2, 3]);
  assert.equal(store.stats.networkBodyBytes, 3072);
  assert.equal(store.stats.networkFetches, 3);
  for (const [i, r] of results.entries()) {
    assert.equal(r.requestIndex, i);
    assertBytesEqual(r.bytes, expectedSlice('A', WINDOWS[i].start, WINDOWS[i].end), WINDOWS[i].label);
  }
});

test('真实 HTTP 回包延迟：返回次序被改变，装配仍按原请求序', async () => {
  const store = new PageStore({
    fetchPage: async (pageNo, signal) => {
      // 用服务端 delayMs 打乱：页 1 慢，页 2、3 快。
      const delay = pageNo === 1 ? 250 : 5;
      const res = await fetch(`${BASE}/api/page?volume=B&page=${pageNo}&delayMs=${delay}`, { signal, cache: 'no-store' });
      return new Uint8Array(await res.arrayBuffer());
    },
    verifyPage,
  });
  store.open('B');
  const WINDOWS = [
    [1024, 3072],
    [2048, 4096],
    [1024, 2048],
  ];
  const tasks = WINDOWS.map(([s, e]) => store.read(s, e));
  const arrivals = [];
  tasks.forEach((p) => p.then((r) => arrivals.push(r.requestIndex)));
  const results = await Promise.all(tasks);
  await new Promise((r) => setTimeout(r, 0));

  // 页 1 慢 → 预览层(0) 与 缩略条(2) 都要等它；放大镜(1) 只读页 2、3，最先到。
  assert.equal(arrivals[0], 1, `最先回包的应是放大镜，实际 ${arrivals}`);
  assert.notDeepEqual(arrivals, [0, 1, 2], `回包次序应被打乱，实际 ${arrivals}`);
  const assembled = results.slice().sort((a, b) => a.requestIndex - b.requestIndex);
  for (const [i, r] of assembled.entries()) {
    assertBytesEqual(r.bytes, expectedSlice('B', WINDOWS[i][0], WINDOWS[i][1]), `装配位 ${i}`);
  }
  assert.equal(store.stats.networkBodyBytes, 3072);
});

test('真实 HTTP 换卷：旧代在途请求作废，新代内容来自新卷', async () => {
  const store = new PageStore({
    fetchPage: async (pageNo, signal) => {
      const volume = store.volumeId; // 读取真实当前卷，模拟服务端按请求卷生成
      const res = await fetch(`${BASE}/api/page?volume=${volume}&page=${pageNo}&delayMs=${pageNo === 1 ? 200 : 10}`, { signal, cache: 'no-store' });
      return new Uint8Array(await res.arrayBuffer());
    },
    verifyPage,
  });
  store.open('A');
  const old = Promise.allSettled([store.read(1024, 2048)]);
  await new Promise((r) => setTimeout(r, 20));
  store.open('B');
  const fresh = await store.read(1024, 2048, 'strip-B');

  const settledOld = await old;
  assert.equal(settledOld[0].status, 'rejected');
  assert.equal(settledOld[0].reason.code, 'STALE_VOLUME');
  assert.equal(fresh.volumeId, 'B');
  assertBytesEqual(fresh.bytes, expectedSlice('B', 1024, 2048));
  assert.notDeepEqual(Array.from(fresh.bytes), Array.from(expectedSlice('A', 1024, 2048)));
});

test('响应头声明与正文字节一致（校验和可被独立复核）', async () => {
  const res = await fetch(`${BASE}/api/page?volume=C&page=7`);
  const bytes = new Uint8Array(await res.arrayBuffer());
  const headerChecksum = res.headers.get('x-page-checksum');
  const check = verifyPage(bytes, { volumeId: 'C', pageNo: 7 });
  assert.equal(check.ok, true);
  assert.equal(check.header.checksum, headerChecksum);
});

test('冷开卷首屏只收 3072 字节而不是整卷 64 KiB（对照量级）', async () => {
  const store = new PageStore({
    fetchPage: async (pageNo) => {
      const res = await fetch(`${BASE}/api/page?volume=A&page=${pageNo}`, { cache: 'no-store' });
      return new Uint8Array(await res.arrayBuffer());
    },
    verifyPage,
  });
  store.open('A');
  const bytes = await store.read(1024, 4096, '首屏三段并集');
  assert.equal(bytes.bytes.byteLength, 3072);
  assert.equal(store.stats.networkBodyBytes, 3072);
  assert.ok(store.stats.networkBodyBytes < VOLUME_BYTES / 10, '远小于整卷');
});
