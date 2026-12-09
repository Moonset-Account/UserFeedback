/*
 * 真实功能与边界条件测试。所有输入均为合成数据，只访问本机内存/IndexedDB。
 * Node 入口运行内存后端用例；浏览器入口额外运行 IndexedDB 持久化用例。
 */

import { MemoryCAS, sha256Hex } from '../src/storage.js';
import { DraftStore, MemoryVersionBackend, naiveAttachmentBytes } from '../src/store.js';
import {
  makeAttachment,
  runRound,
  runNameReplacementEdge,
  attachmentsForSave,
  nameMapForSave,
  NORMAL_NAMES,
  SWAPPED_NAMES,
  ROUND_SAVES,
} from '../src/scenario.js';

function eq(actual, expected, msg) {
  if (!Object.is(actual, expected)) {
    throw new Error(`${msg}：期望 ${expected}，实际 ${actual}`);
  }
}

function ok(cond, msg) {
  if (!cond) throw new Error(msg);
}

function bytesEqual(a, b) {
  const x = a instanceof Uint8Array ? a : new Uint8Array(a);
  const y = b instanceof Uint8Array ? b : new Uint8Array(b);
  if (x.byteLength !== y.byteLength) return false;
  for (let i = 0; i < x.length; i++) if (x[i] !== y[i]) return false;
  return true;
}

async function hashOf(data) {
  return sha256Hex(data);
}

function newMemoryStore() {
  return new DraftStore(new MemoryCAS(), new MemoryVersionBackend());
}

/* 核心用例，内存后端即可运行（Node 与浏览器共用） */
export const memoryTests = [
  {
    name: '正常：32 次连续保存后版本数与每版双附件引用正确',
    async run() {
      const store = newMemoryStore();
      const { versions } = await runRound(store);
      eq(versions.length, ROUND_SAVES, '版本总数');
      for (const v of versions) {
        eq(v.attachments.length, 2, `版本 ${v.id} 附件引用数`);
        ok(v.body.includes(String(v.id)), `版本 ${v.id} 正文`);
      }
    },
  },
  {
    name: '正常：轮末持久化二进制附件总量 = 1024 字节且仅 4 个唯一内容',
    async run() {
      const store = newMemoryStore();
      const { stats, contents } = await runRound(store);
      eq(stats.totalBytes, 1024, '附件区字节总量');
      eq(stats.uniqueBlobs, 4, '唯一附件内容数');
      const expectedHashes = new Set(
        await Promise.all([contents.A, contents.B, contents.C, contents.D].map(hashOf)),
      );
      const keys = new Set(await store.cas.keys());
      eq(keys.size, expectedHashes.size, 'CAS 键集合大小');
      for (const h of expectedHashes) ok(keys.has(h), `CAS 包含哈希 ${h}`);
    },
  },
  {
    name: '正常：按任一版本读出的附件内容与顺序均正确（32 版全量校验）',
    async run() {
      const store = newMemoryStore();
      const { versions, contents } = await runRound(store);
      for (const v of versions) {
        const read = await store.readAttachments(v.id);
        const expected = attachmentsForSave(v.id, contents);
        eq(read.length, expected.length, `版本 ${v.id} 读出数量`);
        for (let i = 0; i < expected.length; i++) {
          eq(read[i].name, expected[i].name, `版本 ${v.id} 第 ${i + 1} 份名称`);
          ok(bytesEqual(read[i].data, expected[i].data), `版本 ${v.id} 第 ${i + 1} 份内容`);
          eq(read[i].hash, await hashOf(expected[i].data), `版本 ${v.id} 第 ${i + 1} 份哈希`);
        }
      }
    },
  },
  {
    name: '边界：同名附件换成不同内容后，旧版本仍解析到旧字节、新版本取新字节',
    async run() {
      const store = newMemoryStore();
      const { X, Z, v1, v2 } = await runNameReplacementEdge(store);
      const oldRead = await store.readAttachments(v1.record.id);
      const newRead = await store.readAttachments(v2.record.id);
      eq(oldRead[0].name, 'note.bin', '旧版附件名');
      eq(newRead[0].name, 'note.bin', '新版附件名');
      ok(bytesEqual(oldRead[0].data, X), '旧版 note.bin 仍是旧内容 X');
      ok(bytesEqual(newRead[0].data, Z), '新版 note.bin 是新内容 Z');
      ok(oldRead[0].hash !== newRead[0].hash, '同名附件哈希不同');
    },
  },
  {
    name: '边界：倒序读取旧版本时内容与名称顺序都正确',
    async run() {
      const store = newMemoryStore();
      const { v1 } = await runNameReplacementEdge(store);
      const forward = await store.readAttachments(v1.record.id);
      const reverse = await store.readAttachments(v1.record.id, { reverse: true });
      eq(reverse.length, 2, '倒序读出数量');
      eq(reverse[0].name, forward[1].name, '倒序第 1 份名称');
      eq(reverse[1].name, forward[0].name, '倒序第 2 份名称');
      ok(bytesEqual(reverse[0].data, forward[1].data), '倒序第 1 份内容');
      ok(bytesEqual(reverse[1].data, forward[0].data), '倒序第 2 份内容');
      /* 主轮也抽样验证倒序 */
      const main = newMemoryStore();
      const round = await runRound(main);
      const fwd = await main.readAttachments(5);
      const rev = await main.readAttachments(5, { reverse: true });
      ok(bytesEqual(rev[0].data, fwd[1].data) && bytesEqual(rev[1].data, fwd[0].data), '主轮第 5 版倒序内容');
    },
  },
  {
    name: '边界：第 17 版起 a.bin/c.bin 名称互换，历史版本引用不受影响',
    async run() {
      const store = newMemoryStore();
      const { contents, versions } = await runRound(store);
      eq(nameMapForSave(1), NORMAL_NAMES, '第 1 版名称映射');
      eq(nameMapForSave(17), SWAPPED_NAMES, '第 17 版名称映射');
      const v16 = versions[15];
      const v17 = versions[16];
      const r16 = await store.readAttachments(16);
      const r17 = await store.readAttachments(17);
      const exp16 = attachmentsForSave(16, contents);
      const exp17 = attachmentsForSave(17, contents);
      for (let i = 0; i < 2; i++) {
        eq(r16[i].name, exp16[i].name, '第 16 版名称');
        eq(r17[i].name, exp17[i].name, '第 17 版名称');
        ok(bytesEqual(r16[i].data, exp16[i].data), '第 16 版内容');
        ok(bytesEqual(r17[i].data, exp17[i].data), '第 17 版内容');
      }
      /* 第 1 版首位是 a.bin→内容A，第 17 版首位是 a.bin→内容C：同名不同哈希 */
      const firstRef = versions[0].attachments[0];
      const swappedRef = versions[16].attachments[0];
      eq(firstRef.name, 'a.bin', '第 1 版首位附件名');
      eq(swappedRef.name, 'a.bin', '第 17 版首位附件名');
      ok(firstRef.hash !== swappedRef.hash, '同名附件跨期哈希必须不同');
      ok(firstRef.hash === await hashOf(contents.A), '第 1 版 a.bin 指向内容 A');
      ok(swappedRef.hash === await hashOf(contents.C), '第 17 版 a.bin 指向内容 C');
      /* 历史版本（第 16 版）的引用哈希保持换名前的值，不被新内容覆盖 */
      ok(versions[15].attachments.some((r) => r.name === 'a.bin' && r.hash === firstRef.hash),
        '第 16 版 a.bin 仍指向旧内容 A');
    },
  },
  {
    name: '边界：零字节附件与同版重复引用均正确去重',
    async run() {
      const store = newMemoryStore();
      const empty = new Uint8Array(0);
      const data = makeAttachment(0x77);
      const saved = await store.saveVersion('零字节与重复引用', [
        { name: 'empty-1.bin', data: empty },
        { name: 'empty-2.bin', data: empty },
        { name: 'dup.bin', data },
        { name: 'dup-again.bin', data: new Uint8Array(data) },
      ]);
      eq(saved.addedBlobs, 2, '仅写入空字节与 data 两个唯一内容');
      const stats = await store.blobStats();
      eq(stats.totalBytes, data.byteLength, '空字节不计体积，重复内容只算一份');
      const read = await store.readAttachments(saved.record.id);
      eq(read.length, 4, '4 条引用全部可读');
      eq(read[0].size, 0, '零字节大小');
      eq(read[0].hash, read[1].hash, '两条零字节引用同一哈希');
      eq(read[2].hash, read[3].hash, '重复内容引用同一哈希');
    },
  },
  {
    name: '边界：引用解析带哈希自检，缺失/错配内容会显式报错',
    async run() {
      const store = newMemoryStore();
      const data = makeAttachment(0x88);
      const { record } = await store.saveVersion('待破坏版本', [{ name: 'x.bin', data }]);
      await store.cas.clear(); // 模拟附件区丢失
      let threw = false;
      try {
        await store.readAttachments(record.id);
      } catch (e) {
        threw = true;
      }
      ok(threw, '缺失内容时读取必须报错');

      const store2 = newMemoryStore();
      const r2 = await store2.saveVersion('错配版本', [{ name: 'y.bin', data }]);
      const tampered = new Uint8Array(data.byteLength);
      tampered.fill(1);
      await store2.cas.put(r2.record.attachments[0].hash, tampered);
      let threw2 = false;
      try {
        await store2.readAttachments(r2.record.id);
      } catch (e) {
        threw2 = true;
      }
      ok(threw2, '内容与引用哈希不符时必须报错');
    },
  },
  {
    name: '对照：朴素按版本重复落盘为 16384 字节（16 KiB），CAS 仅 1024 字节',
    async run() {
      const store = newMemoryStore();
      const { versions, stats } = await runRound(store);
      const naive = naiveAttachmentBytes(versions);
      eq(naive, ROUND_SAVES * 2 * 256, '朴素方案字节数');
      eq(naive, 16384, '朴素方案恰为 16 KiB');
      eq(stats.totalBytes, 1024, 'CAS 方案不超过 1024 字节');
      ok(stats.totalBytes <= 1024, '满足轮末上限约束');
    },
  },
  {
    name: '边界：独立同名换内容场景轮末仅 768 字节（3 份 × 256），复用不新增',
    async run() {
      const store = newMemoryStore();
      const { v3, v4, stats } = await runNameReplacementEdge(store);
      eq(stats.uniqueBlobs, 3, '唯一内容数');
      eq(stats.totalBytes, 768, '附件区字节数');
      eq(v4.addedBlobs, 0, '第 4 版复用已有字节，无新增');
      const rev3 = await store.readAttachments(v3.record.id, { reverse: true });
      eq(rev3[0].name, 'note.bin', '第 3 版倒序首项');
      eq(rev3[1].name, 'other.bin', '第 3 版倒序次项');
    },
  },
  {
    name: '性能：32 次保存与 64 次读取在内存后端 500ms 内完成',
    async run() {
      const store = newMemoryStore();
      const t0 = performance.now();
      const { versions, contents } = await runRound(store);
      for (const v of versions) {
        await store.readAttachments(v.id);
        await store.readAttachments(v.id, { reverse: true });
      }
      const elapsed = performance.now() - t0;
      ok(elapsed < 500, `耗时 ${elapsed.toFixed(1)}ms 应小于 500ms`);
      ok(contents.A.byteLength === 256, '附件仍为 256 字节');
    },
  },
];

/* 浏览器专用：IndexedDB 真实持久化用例 */
export function makeIDBTests(factory) {
  return [
    {
      name: 'IDB：完整 32 版场景在 IndexedDB 持久化且附件区 ≤ 1024 字节',
      async run() {
        const store = await factory();
        await store.reset();
        const { versions, stats, contents } = await runRound(store);
        eq(versions.length, ROUND_SAVES, 'IDB 版本数');
        eq(stats.totalBytes, 1024, 'IDB 附件区字节');
        eq(stats.uniqueBlobs, 4, 'IDB 唯一内容数');
        const read = await store.readAttachments(23);
        const expected = attachmentsForSave(23, contents);
        for (let i = 0; i < 2; i++) {
          ok(bytesEqual(read[i].data, expected[i].data), 'IDB 读取内容一致');
        }
      },
    },
    {
      name: 'IDB：同名换内容 + 倒序读取在持久化后端正确',
      async run() {
        const store = await factory();
        await store.reset();
        const { X, Z, v1, v2 } = await runNameReplacementEdge(store);
        const oldRead = await store.readAttachments(v1.record.id);
        const newRead = await store.readAttachments(v2.record.id);
        ok(bytesEqual(oldRead[0].data, X), 'IDB 旧版内容');
        ok(bytesEqual(newRead[0].data, Z), 'IDB 新版内容');
        const rev = await store.readAttachments(v1.record.id, { reverse: true });
        eq(rev[0].name, 'other.bin', 'IDB 倒序首项');
      },
    },
    {
      name: 'IDB：重新打开库（模拟第二个读取者/刷新）后数据仍在且共享',
      async run() {
        const first = await factory();
        await first.reset();
        const data = makeAttachment(0x44);
        await first.saveVersion('跨连接版本', [{ name: 'shared.bin', data }]);
        const second = await factory(); // 新连接、同一源同一库
        const versions = await second.listVersions();
        eq(versions.length, 1, '新连接可见已持久化版本');
        const read = await second.readAttachments(versions[0].id);
        ok(bytesEqual(read[0].data, data), '新连接读出相同字节');
      },
    },
  ];
}

export async function runSuite(tests) {
  const results = [];
  for (const t of tests) {
    const started = performance.now();
    try {
      await t.run();
      results.push({ name: t.name, ok: true, ms: performance.now() - started });
    } catch (e) {
      results.push({ name: t.name, ok: false, ms: performance.now() - started, error: e.message });
    }
  }
  return results;
}
