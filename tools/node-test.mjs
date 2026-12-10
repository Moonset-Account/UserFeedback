// node-test.mjs —— Node 24 内置环境下的真实逻辑核验
// 运行：node tools/node-test.mjs
// 不依赖任何第三方包、不联网；用内存 localStorage 垫片模拟两个浏览器窗口。
// 浏览器端完整双窗口 UI 核验见 test.html。

import assert from 'node:assert/strict';

// ---------- 浏览器环境垫片 ----------
const storageListeners = [];

// 在普通对象上维护真实自有属性，Object.keys(localStorage) 即可原生枚举键，
// 行为与浏览器 Storage 的键枚举保持一致。
const storageTarget = {};

const localStorageShim = {
  getItem(k) { return Object.prototype.hasOwnProperty.call(storageTarget, k) ? storageTarget[k] : null; },
  setItem(k, v) {
    const old = k in storageTarget ? storageTarget[k] : null;
    storageTarget[k] = String(v);
    for (const cb of storageListeners) cb({ key: k, oldValue: old, newValue: String(v) });
  },
  removeItem(k) {
    const old = k in storageTarget ? storageTarget[k] : null;
    delete storageTarget[k];
    for (const cb of storageListeners) cb({ key: k, oldValue: old, newValue: null });
  },
  get length() { return Object.keys(storageTarget).length; },
  key(i) { return Object.keys(storageTarget)[i]; },
  clear() { for (const k of Object.keys(storageTarget)) delete storageTarget[k]; },
};

globalThis.localStorage = new Proxy(localStorageShim, {
  ownKeys: () => Reflect.ownKeys(storageTarget),
  getOwnPropertyDescriptor: (_t, prop) =>
    Object.prototype.hasOwnProperty.call(storageTarget, prop)
      ? { enumerable: true, configurable: true, writable: true, value: storageTarget[prop] }
      : undefined,
});

globalThis.window = globalThis;
globalThis.window.addEventListener = (type, cb) => {
  if (type === 'storage') storageListeners.push(cb);
};
if (!globalThis.performance) globalThis.performance = (await import('node:perf_hooks')).performance;

let passed = 0;
const results = [];
async function test(name, fn) {
  try {
    await fn();
    passed += 1;
    results.push(['PASS', name]);
  } catch (err) {
    results.push(['FAIL', name, err.message]);
  }
}

// 动态导入放在垫片安装之后
const { buildBody, hashBody, byteLength, BodyStore, BODY_BYTES } = await import('../src/body.js');
const { Control, NetworkError } = await import('../src/control.js');
const { MockFactory, VERSION, STAMPS } = await import('../src/mock-factory.js');
const { ReceiptStore } = await import('../src/store.js');

async function fullReset() {
  for (const k of Object.keys(storageTarget)) delete storageTarget[k];
  storageListeners.length = 0;
  Control.reset();
  await MockFactory.reset();
  BodyStore.reset();
}

// ---------- 公开输入样例（题面随附）----------
// 两窗持独立印次标记，其中一窗重复预约同一份正式印；正文均为 16 KiB。
// 可观察结果：各自能查回原单，重复印次最多发送 16 KiB 正文。
await test('公开样例：两窗独立印次，重复正式印各查回原单且重复印次最多 16 KiB', async () => {
  await fullReset();
  const bodyA = buildBody('RUN-SAMPLE-A');
  const bodyB = buildBody('RUN-SAMPLE-B');
  const hashA = await hashBody(bodyA);
  const hashB = await hashBody(bodyB);
  assert.equal(byteLength(bodyA), BODY_BYTES);
  assert.equal(byteLength(bodyB), BODY_BYTES);

  const a1 = await MockFactory.formal({ runId: 'RUN-SAMPLE-A', windowId: 'win-A', bodyHash: hashA, body: bodyA });
  const b1 = await MockFactory.formal({ runId: 'RUN-SAMPLE-B', windowId: 'win-B', bodyHash: hashB, body: bodyB });
  BodyStore.markUploaded(hashA, 'RUN-SAMPLE-A', BODY_BYTES);
  BodyStore.markUploaded(hashB, 'RUN-SAMPLE-B', BODY_BYTES);

  // A 窗重复预约同一份正式印：只发引用
  const a2 = await MockFactory.formal({ runId: 'RUN-SAMPLE-A', windowId: 'win-A', bodyHash: hashA, bodyRef: true });
  BodyStore.markUploaded(hashA, 'RUN-SAMPLE-A', 0);
  assert.equal(a2.id, a1.id, '重复预约返回同一原单');
  assert.equal(a2.duplicate, true);
  assert.notEqual(a1.id, b1.id, '两窗独立印次原单不同');

  // 各自查回原单
  const listA = await MockFactory.receipts('RUN-SAMPLE-A');
  const listB = await MockFactory.receipts('RUN-SAMPLE-B');
  assert.equal(listA.length, 1);
  assert.equal(listB.length, 1);
  assert.equal(listA[0].id, a1.id);
  assert.equal(listB[0].id, b1.id);

  const stats = await MockFactory.stats();
  assert.equal(stats.formalRegistrations, 2);
  assert.equal(stats.formalDuplicateRejects, 1);

  const budget = BodyStore.getBudget();
  assert.equal(budget.byRun['RUN-SAMPLE-A'], BODY_BYTES, '重复印次最多发送一次完整 16 KiB');
});

// ---------- 用例 1：正文恰好 16 KiB，哈希稳定，相同正文同哈希 ----------
await test('正文精确 16 KiB 且哈希确定', async () => {
  await fullReset();
  const body = buildBody('RUN-001');
  assert.equal(byteLength(body), BODY_BYTES);
  assert.equal(BODY_BYTES, 16 * 1024);
  const h1 = await hashBody(body);
  const h2 = await hashBody(buildBody('RUN-001'));
  assert.equal(h1, h2, '相同正文哈希必须一致');
  assert.match(h1, /^[0-9a-f]{64}$/);
});

// ---------- 用例 2：单调守卫——正式印先成功，迟到试印不回退 ----------
await test('迟到试印回执不得回退已成功的正式印', async () => {
  await fullReset();
  const store = new ReceiptStore('win-A');

  const formal = {
    id: 'rcp-2', runId: 'R1', kind: 'formal', version: VERSION.formal, seq: 2,
    windowId: 'win-B', bodyHash: 'h', stamps: [...STAMPS.formal], duplicate: false, createdAt: 2,
  };
  const r1 = store.ingest(formal);
  assert.equal(r1.headChanged, true);

  const trialLate = {
    id: 'rcp-1', runId: 'R1', kind: 'trial', version: VERSION.trial, seq: 1,
    windowId: 'win-A', bodyHash: 'h', stamps: [...STAMPS.trial], duplicate: false, createdAt: 1,
  };
  const r2 = store.ingest(trialLate);
  assert.equal(r2.ignored, true, '旧版回执必须判旧');
  assert.equal(store.getRun('R1').headId, 'rcp-2', '当前版别保持正式印');
  assert.equal(store.getRun('R1').staleIgnored, 1);
  assert.equal(store.getRun('R1').receipts.length, 2, '旧回执留档可查');
});

// ---------- 用例 3：同回执重复入库幂等，不产生重复条目、不回退 ----------
await test('同一回执重复到达只幂等合并', async () => {
  await fullReset();
  const store = new ReceiptStore('win-A');
  const receipt = {
    id: 'rcp-9', runId: 'R1', kind: 'formal', version: 2, seq: 9,
    windowId: 'win-A', bodyHash: 'h', stamps: [...STAMPS.formal], duplicate: false, createdAt: 9,
  };
  store.ingest(receipt);
  const again = store.ingest({ ...receipt });
  assert.equal(again.duplicate, true);
  store.ingest({ ...receipt });
  assert.equal(store.getRun('R1').receipts.length, 1);
  assert.equal(store.getRun('R1').headId, 'rcp-9');
});

// ---------- 用例 4：模拟印厂正式印幂等，同标记只登记一份 ----------
await test('同一印次正式印全厂只登记一份，重复请求合并为同一回执', async () => {
  await fullReset();
  const body = buildBody('RUN-X');
  const bodyHash = await hashBody(body);
  const first = await MockFactory.formal({ runId: 'RUN-X', windowId: 'win-A', bodyHash, body });
  const second = await MockFactory.formal({ runId: 'RUN-X', windowId: 'win-B', bodyHash, bodyRef: true });
  assert.equal(first.id, second.id, '重复正式印返回同一张回执');
  assert.equal(second.duplicate, true);
  const stats = await MockFactory.stats();
  assert.equal(stats.formalRegistrations, 1);
  assert.ok(stats.formalDuplicateRejects >= 1);
  // 服务端只收到一次完整正文
  assert.equal(stats.bodyBytesByRun['RUN-X'], BODY_BYTES);
});

// ---------- 用例 5：试印 + 正式印正常路径，回执三要素 ----------
await test('试印/正式印回执保留版别、印章顺序、原提交窗', async () => {
  await fullReset();
  const body = buildBody('RUN-Y');
  const bodyHash = await hashBody(body);
  const t = await MockFactory.trial({ runId: 'RUN-Y', windowId: 'win-A', bodyHash, body });
  const f = await MockFactory.formal({ runId: 'RUN-Y', windowId: 'win-B', bodyHash, bodyRef: true });
  assert.equal(t.version, 1);
  assert.deepEqual(t.stamps, ['试印校验章', '试印骑缝章']);
  assert.equal(t.windowId, 'win-A');
  assert.equal(f.version, 2);
  assert.deepEqual(f.stamps, ['受理章', '正式生产章', '出厂核验章']);
  assert.equal(f.windowId, 'win-B');
  const list = await MockFactory.receipts('RUN-Y');
  assert.equal(list.length, 2);
  assert.deepEqual(list.map((r) => r.id), [t.id, f.id], '回执按全局序号排序');
});

// ---------- 用例 6：网络短断抛 NetworkError，且不产生登记；恢复后可重取 ----------
await test('网络短断请求失败不登记，恢复后重新取得同一回执', async () => {
  await fullReset();
  const body = buildBody('RUN-Z');
  const bodyHash = await hashBody(body);
  await MockFactory.formal({ runId: 'RUN-Z', windowId: 'win-A', bodyHash, body });

  Control.setMode('offline');
  await assert.rejects(
    () => MockFactory.trial({ runId: 'RUN-Z', windowId: 'win-A', bodyHash, bodyRef: true }),
    (e) => e instanceof NetworkError,
  );
  const statsOffline = await MockFactory.stats();
  assert.equal(statsOffline.trialRegistrations, 0, '离线请求不得登记');

  Control.setMode('online');
  const list = await MockFactory.receipts('RUN-Z');
  assert.equal(list.length, 1);
  assert.equal(list[0].kind, 'formal', '恢复后查回原正式印原单');
});

// ---------- 用例 7：滞留放行模拟回执迟到，配合守卫不回退 ----------
await test('请求滞留放行（迟到回执）后版别不回退', async () => {
  await fullReset();
  Control.setLatency(0);
  const store = new ReceiptStore('win-A');
  const body = buildBody('RUN-L');
  const bodyHash = await hashBody(body);

  Control.hold('trial');
  let trialSettled = false;
  const trialP = MockFactory.trial({ runId: 'RUN-L', windowId: 'win-A', bodyHash, body })
    .then((r) => { trialSettled = true; return r; });
  await new Promise((r) => setTimeout(r, 80));
  assert.equal(trialSettled, false, '试印回执应处于滞留状态');

  const formal = await MockFactory.formal({ runId: 'RUN-L', windowId: 'win-B', bodyHash, bodyRef: true });
  store.ingest(formal);

  Control.release('trial');
  const trial = await trialP;
  const rr = store.ingest(trial);
  assert.equal(rr.ignored, true);
  assert.equal(store.getRun('RUN-L').headId, formal.id);
  Control.setLatency(30);
});

// ---------- 用例 8：正文预算——同印次多次操作合计一次完整正文 ----------
await test('同一印次全程只传一次完整 16 KiB 正文', async () => {
  await fullReset();
  const body = buildBody('RUN-B');
  const bodyHash = await hashBody(body);
  BodyStore.save(bodyHash, body);

  // 首次完整上传
  const r1 = await MockFactory.formal({ runId: 'RUN-B', windowId: 'win-A', bodyHash, body });
  BodyStore.markUploaded(bodyHash, 'RUN-B', BODY_BYTES);
  // 第二次：客户端已上传过，只发引用
  const r2 = await MockFactory.formal({ runId: 'RUN-B', windowId: 'win-B', bodyHash, bodyRef: true });
  BodyStore.markUploaded(bodyHash, 'RUN-B', 0);
  assert.equal(r1.id, r2.id);

  const budget = BodyStore.getBudget();
  assert.equal(budget.byRun['RUN-B'], BODY_BYTES);
  assert.equal(budget.fullBodyUploads, 1);
  assert.equal(budget.referenceUploads, 1);
  const stats = await MockFactory.stats();
  assert.equal(stats.bodyBytesByRun['RUN-B'], BODY_BYTES, '服务端侧同样只收到一次完整正文');
});

// ---------- 用例 9：不同印次可用相同正文，引用提交零字节 ----------
await test('不同印次相同正文以哈希引用提交，服务端零正文接收', async () => {
  await fullReset();
  const body = buildBody('SHARED');
  const bodyHash = await hashBody(body);
  await MockFactory.formal({ runId: 'RUN-1', windowId: 'win-A', bodyHash, body });
  const f2 = await MockFactory.formal({ runId: 'RUN-2', windowId: 'win-A', bodyHash, bodyRef: true });
  assert.equal(f2.duplicate, false, '新印次是独立登记');
  const stats = await MockFactory.stats();
  assert.equal(stats.formalRegistrations, 2);
  assert.equal(stats.bodyBytesByRun['RUN-2'], 0, '引用提交服务端收到 0 字节正文');
  // 未登记过的哈希不能凭空引用
  await assert.rejects(
    () => MockFactory.formal({ runId: 'RUN-3', windowId: 'win-A', bodyHash: 'unknown', bodyRef: true }),
    /不存在该正文哈希/,
  );
});

// ---------- 用例 10：跨窗口 BroadcastChannel 同步 ----------
await test('两个 ReceiptStore 通过 BroadcastChannel 互相同步回执', async () => {
  await fullReset();
  const a = new ReceiptStore('win-A');
  const b = new ReceiptStore('win-B');
  a.ingest({
    id: 'rcp-1', runId: 'R1', kind: 'formal', version: 2, seq: 1,
    windowId: 'win-A', bodyHash: 'h', stamps: [...STAMPS.formal], duplicate: false, createdAt: 1,
  });
  await new Promise((r) => setTimeout(r, 60));
  assert.equal(b.getRun('R1')?.headId, 'rcp-1', 'B 窗应收到 A 窗回执');
  assert.equal(b.getRun('R1').receipts[0].windowId, 'win-A', '原提交窗信息保留');
});

// ---------- 用例 11：性能——1000 张旧回执冲击，守卫零回退且耗时可控 ----------
await test('1000 张迟到旧回执冲击下版别零回退、耗时 < 1s', async () => {
  await fullReset();
  const store = new ReceiptStore('win-A');
  store.ingest({
    id: 'head', runId: 'R1', kind: 'formal', version: 2, seq: 1,
    windowId: 'win-A', bodyHash: 'h', stamps: [...STAMPS.formal], duplicate: false, createdAt: 0,
  });
  const stale = Array.from({ length: 1000 }, (_, i) => ({
    id: `s-${i}`, runId: 'R1', kind: 'trial', version: 1, seq: 900000 + i,
    windowId: 'win-B', bodyHash: 'h', stamps: [...STAMPS.trial], duplicate: false, createdAt: 10 + i,
  }));
  const t0 = performance.now();
  for (const r of stale) store.ingest(r);
  const elapsed = performance.now() - t0;
  assert.equal(store.getRun('R1').headId, 'head');
  assert.equal(store.getRun('R1').staleIgnored, 1000);
  assert.equal(store.getRun('R1').receipts.length, 1001);
  assert.ok(elapsed < 1000, `耗时 ${elapsed.toFixed(1)}ms 应小于 1000ms`);
});

// ---------- 用例 12：空印次查询安全返回 ----------
await test('未登记印次查询返回空数组', async () => {
  await fullReset();
  const list = await MockFactory.receipts('NOT-EXIST');
  assert.deepEqual(list, []);
});

// ---------- 输出 ----------
for (const [status, name, errMsg] of results) {
  if (status === 'PASS') {
    console.log(`✓ ${name}`);
  } else {
    console.log(`✗ ${name}\n    ${errMsg}`);
  }
}
console.log(`\n合计 ${results.length} 项：通过 ${passed}，失败 ${results.length - passed}`);
process.exit(passed === results.length ? 0 : 1);
