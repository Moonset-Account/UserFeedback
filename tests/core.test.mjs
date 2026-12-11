// tests/core.test.mjs
// Node 内置测试运行器：
//  1) 合成清单/样例契约的纯逻辑断言（正常 + 边界）；
//  2) 用内存 FakeCacheStorage 跑 cache-box 的完整编排：
//     装载 → 逐字节核验 → 探针计数的单次退场 → 退场结果 → 幂等 → 持久标记启动 → 重置。
// 运行：node --test tests/core.test.mjs  或  npm run test:core

import test from 'node:test';
import assert from 'node:assert/strict';

import {
  NAMESPACES,
  SAMPLE_NAMESPACE_IDS,
  SAMPLE_SHARED_PATH,
  REVIEW_NAMESPACE_ID,
  PUBLIC_CURRENT_ID,
  PUBLIC_LEGACY_ID,
  LOOKALIKE_NAMESPACE_ID,
  SHARED_HALL_PATHS,
  entryBytes,
  manifestByteSize,
  planExit,
  getNamespace,
} from '../src/fixtures.js';
import { createBox, createMemoryStorage } from '../src/cache-box.js';
import { FakeCacheStorage } from './fake-cache.js';

const ORIGIN = 'http://localhost:8123';

function makeBox({ storage = createMemoryStorage(), caches = new FakeCacheStorage() } = {}) {
  const box = createBox({
    caches,
    crypto: globalThis.crypto,
    Response: globalThis.Response,
    storage,
    origin: ORIGIN,
    now: () => '2026-12-11T00:00:00.000Z',
  });
  return { box, caches, storage };
}

test('清单结构：四个活动命名空间，样例三命名空间 id 与题面完全一致', () => {
  assert.deepEqual(SAMPLE_NAMESPACE_IDS, ['ex-public', 'ex-staff', 'ex-stafford']);
  const ids = NAMESPACES.map((n) => n.id);
  assert.ok(ids.includes(PUBLIC_CURRENT_ID), '本届公开 ex-public');
  assert.ok(ids.includes(PUBLIC_LEGACY_ID), '旧届公开 ex-public-2025');
  assert.ok(ids.includes(REVIEW_NAMESPACE_ID), '评议包 ex-staff');
  assert.ok(ids.includes(LOOKALIKE_NAMESPACE_ID), '近名活动 ex-stafford');
  assert.equal(new Set(ids).size, ids.length, '命名空间 id 唯一');

  for (const id of SAMPLE_NAMESPACE_IDS) {
    const ns = getNamespace(id);
    assert.ok(ns, `样例命名空间 ${id} 存在`);
    assert.ok(ns.entries.some((e) => e.path === SAMPLE_SHARED_PATH),
      `${id} 含相同相对 URL ${SAMPLE_SHARED_PATH}`);
  }
});

test('样例契约：同一相对 URL 在三个命名空间下正文两两不同且含各自命名空间标记', () => {
  const bodies = SAMPLE_NAMESPACE_IDS.map((id) => {
    const entry = getNamespace(id).entries.find((e) => e.path === SAMPLE_SHARED_PATH);
    return new TextDecoder().decode(entryBytes(entry));
  });
  assert.equal(new Set(bodies).size, 3, '三份正文互不相同');
  for (const [id, body] of zip(SAMPLE_NAMESPACE_IDS, bodies)) {
    assert.ok(body.includes(id), `正文包含命名空间标记 ${id}`);
  }
});

function zip(a, b) {
  return a.map((x, i) => [x, b[i]]);
}

test('边界样本：二进制 blob 覆盖全部 0x00–0xff 且各命名空间不同', () => {
  const blobs = SAMPLE_NAMESPACE_IDS.map((id) => {
    const entry = getNamespace(id).entries.find((e) => e.path === '/hall/blob.bin');
    assert.equal(entry.contentType, 'application/octet-stream');
    return entryBytes(entry);
  });
  for (const blob of blobs) {
    assert.equal(blob.length, 512);
    const values = new Set(blob);
    assert.equal(values.size, 256, '512 字节中覆盖全部 256 个字节值');
    assert.ok(blob.includes(0x00) && blob.includes(0xff), '包含 NUL 与 0xFF');
  }
  assert.notDeepEqual(blobs[0], blobs[1]);
  assert.notDeepEqual(blobs[1], blobs[2]);
});

test('数据最小化：全部键为同源相对路径，清单体积有界，不含凭据类字段', () => {
  const size = manifestByteSize();
  assert.ok(size.entries >= 20, '条目数量充足');
  assert.ok(size.bytes < 200 * 1024, `合成清单总体积应小于 200KB，实际 ${size.bytes}`);
  for (const ns of NAMESPACES) {
    for (const entry of ns.entries) {
      assert.ok(entry.path.startsWith('/'), `${ns.id} 的路径必须是同源相对路径：${entry.path}`);
      assert.doesNotMatch(entry.path, /^https?:\/\//, '不得出现外部 URL 键');
    }
  }
  const serialized = JSON.stringify(NAMESPACES);
  assert.doesNotMatch(serialized, /(password|passwd|secret|api[_-]?key|credential|cookie)\s*"/i,
    '合成清单不得包含凭据类字段');
});

test('退场计划：恰好一个删除目标 ex-staff，且只计划一次命名空间删除', () => {
  const plan = planExit();
  assert.equal(plan.operation, 'cache-storage.delete-namespace');
  assert.equal(plan.deleteCalls, 1);
  assert.equal(plan.targetNamespace, 'ex-staff');
  assert.ok(plan.targetPaths.length >= 5, '评议包含多个 URL（整命名空间删除可一次覆盖）');
  assert.deepEqual(plan.survivorNamespaces.sort(), ['ex-public', 'ex-public-2025', 'ex-stafford'].sort());
});

test('编排（FakeCache）：装载后全部 URL 逐字节核验通过，跨命名空间同路径不串字节', async () => {
  const { box, caches } = makeBox();
  const t0 = performance.now();
  await box.seedAll();
  const seedMs = performance.now() - t0;

  assert.deepEqual(await caches.keys(), NAMESPACES.map((n) => n.id));
  const report = await box.verifyAll();
  assert.equal(report.total, manifestByteSize().entries);
  assert.equal(report.unreadableCount, 0);
  assert.equal(report.mismatchCount, 0);
  assert.ok(report.allByteExact);

  // 同路径 /hall/notice.txt 的三次读取必须返回各自的期望哈希。
  const hashes = new Map();
  for (const id of SAMPLE_NAMESPACE_IDS) {
    const entry = getNamespace(id).entries.find((e) => e.path === SAMPLE_SHARED_PATH);
    const result = await box.readEntry(id, entry);
    assert.ok(result.readable, `${id}/${SAMPLE_SHARED_PATH} 可读`);
    assert.ok(result.byteExact, `${id} 原字节一致`);
    hashes.set(id, result.sha256);
  }
  assert.equal(new Set(hashes.values()).size, 3, '三个命名空间同 URL 的哈希两两不同');

  // 重复核验（模拟多次点击）仍然通过 —— 验证假存储/编排的可重复性。
  const report2 = await box.verifyAll();
  assert.ok(report2.allByteExact);

  const verifyMs = performance.now() - t0;
  assert.ok(verifyMs < 5000, `装载+两轮核验应在 5s 内完成，实际 ${verifyMs.toFixed(1)}ms`);
  console.log(`[perf] seed+verify x2: ${verifyMs.toFixed(1)}ms, seed only ${seedMs.toFixed(1)}ms, ${manifestByteSize().bytes} bytes`);
});

test('编排（FakeCache）：退场恰好调用一次 delete("ex-staff")，结果符合题面可观察结果', async () => {
  const { box, caches } = makeBox();
  await box.seedAll();

  // 边界诱饵：与 ex-staff 名称相近的额外缓存，退场不得波及。
  const decoy = await caches.open('ex-staff-boundary-decoy');
  await decoy.put('http://localhost:8123/decoy.txt',
    new Response(new TextEncoder().encode('decoy-bytes'), { headers: { 'Content-Type': 'text/plain' } }));

  const spy = caches.spyOnDelete();
  const exitResult = await box.exitReviewPackage();

  assert.equal(exitResult.deleteCalls, 1);
  assert.equal(exitResult.targetNamespace, 'ex-staff');
  assert.equal(exitResult.alreadyExited, false);
  assert.equal(exitResult.deleted, true);
  assert.deepEqual(spy.calls, ['ex-staff'], '原生 delete 探针记录：仅一次且目标完整名精确匹配');
  spy.restore();

  // 命名空间层面：ex-staff 消失，其余（含近名 ex-stafford 与诱饵）都在。
  const keys = await caches.keys();
  assert.ok(!keys.includes('ex-staff'), 'ex-staff 已从键列表移除');
  for (const survivor of ['ex-public', 'ex-public-2025', 'ex-stafford', 'ex-staff-boundary-decoy']) {
    assert.ok(keys.includes(survivor), `${survivor} 仍然存在`);
  }

  // 退场结果核验：目标全部不可读 + 幸存全部原字节一致。
  const outcome = await box.verifyExitOutcome();
  assert.ok(outcome.ok, JSON.stringify({ targetAbsent: outcome.targetNamespaceAbsent, targetAllUnreadable: outcome.targetAllUnreadable, survivorsExact: outcome.survivorsAllExact }, null, 2));
  assert.equal(outcome.targetNamespaceAbsent, true);
  assert.equal(outcome.targetAllUnreadable, true);
  assert.equal(outcome.survivorsAllExact, true);

  // 显式逐条确认 ex-staff 的每个 URL 都不可读，且不会因 open 被复活。
  const staffNs = getNamespace(REVIEW_NAMESPACE_ID);
  assert.equal(await caches.has(REVIEW_NAMESPACE_ID), false);
  for (const entry of staffNs.entries) {
    const r = await box.readEntry(REVIEW_NAMESPACE_ID, entry);
    assert.equal(r.readable, false);
    assert.equal(r.reason, 'namespace-absent');
  }
  assert.equal(await caches.has(REVIEW_NAMESPACE_ID), false, '只读核验不得重新创建 ex-staff');

  // 审计计数与探针一致。
  const audit = box.getAudit();
  assert.equal(audit.deleteOperations, 1);
  assert.deepEqual(audit.nativeDeleteTargets, ['ex-staff']);
});

test('边界：同一会话重复调用退场不产生第二次删除', async () => {
  const { box, caches } = makeBox();
  await box.seedAll();
  const spy = caches.spyOnDelete();

  const first = await box.exitReviewPackage();
  const second = await box.exitReviewPackage(); // 模拟重复点击/重复调用
  assert.equal(first.deleteCalls, 1);
  assert.equal(second.alreadyExited, true);
  assert.equal(second.deleteCalls, 0);
  assert.deepEqual(spy.calls, ['ex-staff']);
  spy.restore();
});

test('边界：退场后新启动（持久标记）不会复活 ex-staff，且零删除调用', async () => {
  const storage = createMemoryStorage();
  const caches = new FakeCacheStorage();
  const first = makeBox({ storage, caches }).box;
  await first.seedAll();
  await first.exitReviewPackage();

  // 模拟页面刷新：新的 box 实例、同一持久存储与同一 Cache 后端。
  const second = makeBox({ storage, caches });
  const boot = await second.box.boot();
  assert.equal(boot.staffExited, true);
  assert.equal(await caches.has('ex-staff'), false, '启动不得重新装载退场目标');
  assert.ok((await caches.keys()).includes('ex-public'), '幸存命名空间仍在');

  const spy = caches.spyOnDelete();
  const again = await second.box.exitReviewPackage();
  assert.equal(again.alreadyExited, true);
  assert.deepEqual(spy.calls, [], '带持久标记的退场动作为零删除');
  spy.restore();

  const outcome = await second.box.verifyExitOutcome();
  assert.ok(outcome.ok);
});

test('重置演示：只写入（put）恢复 ex-staff，全程不调用 delete', async () => {
  const { box, caches } = makeBox();
  await box.seedAll();
  await box.exitReviewPackage();
  assert.equal(await caches.has('ex-staff'), false);

  const spy = caches.spyOnDelete();
  await box.resetDemo();
  assert.deepEqual(spy.calls, [], '重置过程不得调用 caches.delete');
  spy.restore();

  assert.equal(await caches.has('ex-staff'), true, 'put 重新装载后 ex-staff 恢复');
  const report = await box.verifyAll();
  assert.ok(report.allByteExact, '重置后全部 URL 恢复原字节');

  // 重置后可以再次正常退场，仍恰好一次删除。
  const spy2 = caches.spyOnDelete();
  const result = await box.exitReviewPackage();
  assert.equal(result.deleteCalls, 1);
  assert.deepEqual(spy2.calls, ['ex-staff']);
  spy2.restore();
});

test('缺失环境时 createBox 抛出可读错误（防御性）', () => {
  assert.throws(() => createBox({ caches: undefined, crypto: globalThis.crypto }), /Cache Storage/);
  assert.throws(() => createBox({ caches: new FakeCacheStorage(), crypto: {} }), /WebCrypto|crypto.subtle/);
});
