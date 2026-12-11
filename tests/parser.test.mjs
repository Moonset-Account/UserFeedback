#!/usr/bin/env node
// 纯逻辑单元 / 边界测试：不启动浏览器、不联网。
// 运行：node tests/parser.test.mjs （或 npm run test:unit）

import assert from 'node:assert/strict';
import {
  KIND_A,
  KIND_B,
  PREFIX_LENGTH,
  PACKAGE_BYTES,
  MIXED_BUDGET_BYTES,
  DOCS,
  EDGE_DOCS,
  getDoc,
  encodeManuscript,
  buildPackage,
  parsePackage,
  planChunkSizes,
  planChunkDelays,
} from '../src/shared/protocol.js';
import { ManuscriptPipeline } from '../src/shared/pipeline.js';
import { PackageRegistry } from '../src/browser/registry.js';

let passed = 0;
let failed = 0;
const failures = [];

function group(name) {
  console.log(`\n■ ${name}`);
}

async function test(name, fn) {
  try {
    await fn();
    passed += 1;
    console.log(`  ✓ ${name}`);
  } catch (err) {
    failed += 1;
    failures.push({ name, err });
    console.error(`  ✗ ${name}`);
    console.error(`    ${(err && err.stack ? err.stack : String(err)).split('\n').slice(0, 5).join('\n    ')}`);
  }
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

let _sharedPkgs = null;
function sharedPackages() {
  if (!_sharedPkgs) {
    _sharedPkgs = {
      A: parsePackage(buildPackage('A')),
      B: parsePackage(buildPackage('B')),
    };
  }
  return _sharedPkgs;
}

/** 以给定块序列驱动管线，并等异步包加载续跑完成。 */
async function drive(docOrBytes, chunks, options = {}) {
  const bytes = docOrBytes instanceof Uint8Array ? docOrBytes : encodeManuscript(docOrBytes);
  const pkgs = options.pkgs || sharedPackages();
  const requestedKinds = [];
  const provider = options.provider || (async (kind) => {
    requestedKinds.push(kind);
    if (options.delayPackage) await tick();
    return pkgs[kind];
  });
  const lines = [];
  const phases = [];
  const errors = [];
  const pipeline = new ManuscriptPipeline({
    packageProvider: provider,
    onLine: (line) => lines.push(line.text),
    onPhase: (s) => phases.push(s.phase),
    onError: (err) => errors.push(err),
  });
  for (const chunk of chunks) pipeline.feed(chunk);
  pipeline.end();
  await tick();
  await tick();
  return { pipeline, lines, phases, errors, requestedKinds };
}

function fixedChunks(bytes, size) {
  const chunks = [];
  for (let off = 0; off < bytes.length; off += size) chunks.push(bytes.subarray(off, Math.min(off + size, bytes.length)));
  return chunks;
}

function seededRandom(seed) {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

async function main() {
  // -------------------------------------------------------------------------
  group('公开样例字节约定');
  // -------------------------------------------------------------------------

  await test('A/B 稿件前三字节严格为 50 51 41 / 50 51 42', () => {
    const a = encodeManuscript(DOCS[0]);
    const b = encodeManuscript(DOCS[2]);
    assert.deepEqual(Array.from(a.subarray(0, 3)), [0x50, 0x51, KIND_A]);
    assert.deepEqual(Array.from(b.subarray(0, 3)), [0x50, 0x51, KIND_B]);
    assert.equal(KIND_A, 0x41);
    assert.equal(KIND_B, 0x42);
  });

  await test('所有语料首两字节均为 50 51（错误魔数语料除外）', () => {
    for (const doc of DOCS) {
      const head = encodeManuscript(doc).subarray(0, 2);
      assert.deepEqual(Array.from(head), [0x50, 0x51], doc.id);
    }
    assert.deepEqual(Array.from(encodeManuscript(getDoc('edge-bad-magic')).subarray(0, 2)), [0x58, 0x51]);
  });

  // -------------------------------------------------------------------------
  group('阅读包体积预算与容器');
  // -------------------------------------------------------------------------

  await test('A 包恰为 7168 B，B 包 9216 B，合计恰为 16384 B（16 KiB 边界）', () => {
    assert.equal(PACKAGE_BYTES.A, 7168);
    assert.equal(PACKAGE_BYTES.B, 9216);
    assert.equal(PACKAGE_BYTES.A + PACKAGE_BYTES.B, MIXED_BUDGET_BYTES);
    assert.equal(MIXED_BUDGET_BYTES, 16 * 1024);
    assert.equal(buildPackage('A').length, 7168);
    assert.equal(buildPackage('B').length, 9216);
  });

  await test('阅读包可回读，清单声明的分帧与格式一致', () => {
    const a = parsePackage(buildPackage('A'));
    const b = parsePackage(buildPackage('B'));
    assert.equal(a.kind, 'A');
    assert.equal(a.manifest.framing, 'newline-text');
    assert.equal(b.kind, 'B');
    assert.equal(b.manifest.framing, 'length-records');
    assert.equal(b.manifest.recordLengthBytes, 2);
    assert.ok(a.manifest.theme.paper);
    assert.ok(b.payload.rules.length >= 4);
    assert.throws(() => parsePackage(new Uint8Array([1, 2, 3, 4])), /魔数/);
  });

  // -------------------------------------------------------------------------
  group('端到端管线：正常稿件 + 任意切分边界');
  // -------------------------------------------------------------------------

  for (const doc of DOCS) {
    await test(`整包一次到达：${doc.id} 全部行正确解出`, async () => {
      const result = await drive(doc, [encodeManuscript(doc)]);
      assert.equal(result.pipeline.phase, 'done');
      assert.deepEqual(result.lines, doc.lines);
      assert.deepEqual(result.requestedKinds, [doc.kind]);
      assert.equal(result.errors.length, 0);
    });
  }

  for (const doc of DOCS) {
    await test(`固定块大小 1..12 逐块喂入：${doc.id}`, async () => {
      const bytes = encodeManuscript(doc);
      for (const size of [1, 2, 3, 4, 5, 7, 8, 11, 12]) {
        const result = await drive(bytes, fixedChunks(bytes, size), { delayPackage: true });
        assert.equal(result.pipeline.phase, 'done', `${doc.id} size=${size} phase=${result.pipeline.phase} ${result.errors[0]?.message || ''}`);
        assert.deepEqual(result.lines, doc.lines, `${doc.id} size=${size}`);
        assert.deepEqual(result.requestedKinds, [doc.kind]);
      }
    });
  }

  await test('二分切分覆盖每个字节边界（所有正常语料）', async () => {
    for (const doc of DOCS) {
      const bytes = encodeManuscript(doc);
      for (let cut = 1; cut < bytes.length; cut += 1) {
        const chunks = [bytes.subarray(0, cut), bytes.subarray(cut)];
        const result = await drive(bytes, chunks);
        assert.equal(result.pipeline.phase, 'done', `${doc.id} cut=${cut}: ${result.errors[0]?.message || result.pipeline.phase}`);
        assert.deepEqual(result.lines, doc.lines, `${doc.id} cut=${cut}`);
      }
    }
  });

  await test('随机切分 300 次（种子可复现）全部正确', async () => {
    const rnd = seededRandom(0x50514142);
    for (let trial = 0; trial < 300; trial += 1) {
      const doc = DOCS[Math.floor(rnd() * DOCS.length)];
      const bytes = encodeManuscript(doc);
      const chunks = [];
      let off = 0;
      while (off < bytes.length) {
        const size = 1 + Math.floor(rnd() * 97);
        chunks.push(bytes.subarray(off, Math.min(off + size, bytes.length)));
        off += size;
      }
      const result = await drive(bytes, chunks);
      assert.equal(result.pipeline.phase, 'done', `trial=${trial} doc=${doc.id} ${result.errors[0]?.message || ''}`);
      assert.deepEqual(result.lines, doc.lines, `trial=${trial} doc=${doc.id}`);
    }
  });

  await test('块间异步让出事件循环时结果同样正确', async () => {
    const doc = DOCS[3]; // b-delta，记录跨块
    const bytes = encodeManuscript(doc);
    const pipeline = new ManuscriptPipeline({
      packageProvider: async (kind) => sharedPackages()[kind],
      onLine: () => {},
    });
    for (const chunk of fixedChunks(bytes, 5)) {
      pipeline.feed(chunk);
      await Promise.resolve();
    }
    pipeline.end();
    await tick();
    assert.equal(pipeline.phase, 'done');
    assert.deepEqual(pipeline.lines, doc.lines);
    assert.equal(pipeline.bodyBytes, bytes.length - PREFIX_LENGTH);
  });

  await test('正文计数字节数等于总长减 3 字节前缀（含排队后续解路径）', async () => {
    const doc = DOCS[0];
    const bytes = encodeManuscript(doc);
    const result = await drive(bytes, fixedChunks(bytes, 23));
    assert.equal(result.pipeline.phase, 'done');
    assert.equal(result.pipeline.bodyBytes, bytes.length - 3);
  });

  // -------------------------------------------------------------------------
  group('前缀不足 / 非法输入：绝不猜测');
  // -------------------------------------------------------------------------

  await test('只到 1 或 2 字节（流仍开放）时停在 awaiting-prefix，无行、无包请求', async () => {
    // 模拟题面“前缀首块已抵达、第三字节尚未到达”的真实窗口：不调用 end()。
    const bytes = encodeManuscript(DOCS[0]);
    for (const n of [1, 2]) {
      const requested = [];
      const lines = [];
      const pipeline = new ManuscriptPipeline({
        packageProvider: async (kind) => {
          requested.push(kind);
          return sharedPackages()[kind];
        },
        onLine: (line) => lines.push(line.text),
      });
      pipeline.feed(bytes.subarray(0, n));
      await tick();
      assert.equal(pipeline.phase, 'awaiting-prefix');
      assert.equal(pipeline.prefixBytes, n);
      assert.equal(pipeline.kind, null);
      assert.equal(lines.length, 0);
      assert.equal(requested.length, 0);
      pipeline.close();
    }
  });

  await test('前缀到 2 字节后补齐第三字节与正文，可正常续解', async () => {
    const doc = DOCS[1];
    const bytes = encodeManuscript(doc);
    const result = await drive(bytes, [bytes.subarray(0, 2), bytes.subarray(2)]);
    assert.equal(result.pipeline.phase, 'done');
    assert.equal(result.pipeline.kind, 'A');
    assert.deepEqual(result.lines, doc.lines);
  });

  await test('第三字节 0x43(C) 被拦截为 unknown-kind，不请求任何阅读包、不出行', async () => {
    const doc = getDoc('edge-bad-kind');
    const result = await drive(doc, [encodeManuscript(doc)]);
    assert.equal(result.pipeline.phase, 'error');
    assert.equal(result.pipeline.error.code, 'unknown-kind');
    assert.equal(result.lines.length, 0);
    assert.equal(result.requestedKinds.length, 0);
    assert.match(result.errors[0].message, /43/);
  });

  await test('错误魔数 58 51 被拦截为 bad-magic', async () => {
    const result = await drive(getDoc('edge-bad-magic'), [encodeManuscript(getDoc('edge-bad-magic'))]);
    assert.equal(result.pipeline.phase, 'error');
    assert.equal(result.pipeline.error.code, 'bad-magic');
    assert.equal(result.lines.length, 0);
  });

  await test('流在仅 2 字节前缀时结束 -> prefix-incomplete', async () => {
    const bytes = encodeManuscript(DOCS[0]);
    const pipeline = new ManuscriptPipeline({ packageProvider: async () => sharedPackages().A });
    pipeline.feed(bytes.subarray(0, 2));
    pipeline.end();
    await tick();
    assert.equal(pipeline.phase, 'error');
    assert.equal(pipeline.error.code, 'prefix-incomplete');
  });

  // -------------------------------------------------------------------------
  group('分块节拍规划');
  // -------------------------------------------------------------------------

  await test('prefix2 首块 2 字节、次块 1 字节，其余按 chunk 切分', () => {
    const sizes = planChunkSizes(100, { preset: 'prefix2', chunk: 48 });
    assert.deepEqual(sizes.slice(0, 2), [2, 1]);
    assert.deepEqual(sizes, [2, 1, 48, 48, 1]);
    const delays = planChunkDelays(sizes, { hold: 1200, step: 90 });
    assert.deepEqual(delays, [0, 1200, 90, 90, 90]);
  });

  await test('prefix1 首块仅 1 字节，第二块含第二魔数字节与第三字节', () => {
    const sizes = planChunkSizes(50, { preset: 'prefix1', chunk: 20 });
    assert.deepEqual(sizes.slice(0, 2), [1, 2]);
    assert.equal(sizes.reduce((a, b) => a + b, 0), 50);
  });

  await test('instant 与显式 cuts 规划守恒', () => {
    assert.deepEqual(planChunkSizes(123, { preset: 'instant' }), [123]);
    const sizes = planChunkSizes(10, { cuts: '2,1,rest', chunk: 5 });
    assert.deepEqual(sizes, [2, 1, 7]);
  });

  // -------------------------------------------------------------------------
  group('PackageRegistry：懒加载 / 并发去重 / A-B 隔离');
  // -------------------------------------------------------------------------

  await test('并发两次 acquire(A) 只发一次请求，之后走缓存；再 acquire(B) 才请求 B', async () => {
    const calls = [];
    const registry = new PackageRegistry({
      urls: { A: 'packages/reader-a.pkg', B: 'packages/reader-b.pkg' },
      fetchImpl: async (url) => {
        calls.push(url);
        const kind = url.endsWith('reader-a.pkg') ? 'A' : 'B';
        const pkg = buildPackage(kind);
        return { ok: true, status: 200, arrayBuffer: async () => pkg.buffer };
      },
    });
    const [a1, a2] = await Promise.all([registry.acquire('A'), registry.acquire('A')]);
    assert.equal(a1.kind, 'A');
    assert.equal(a2, a1); // 同一缓存对象
    assert.equal(calls.length, 1);
    await registry.acquire('A');
    assert.equal(calls.length, 1);
    const b = await registry.acquire('B');
    assert.equal(b.kind, 'B');
    assert.deepEqual(calls, ['packages/reader-a.pkg', 'packages/reader-b.pkg']);
    const ledger = registry.snapshotLedger();
    assert.equal(ledger.totals.A.requests, 1);
    assert.equal(ledger.totals.A.bytes, 7168);
    assert.equal(ledger.totals.B.requests, 1);
    assert.equal(ledger.totals.B.bytes, 9216);
    assert.equal(ledger.totals.totalBytes, 16384);
  });

  await test('A 场景的提供者调用序列中永远不会出现 B', async () => {
    const requested = [];
    const registry = new PackageRegistry({
      urls: { A: 'a.pkg', B: 'b.pkg' },
      fetchImpl: async (url) => ({ ok: true, arrayBuffer: async () => buildPackage(url === 'a.pkg' ? 'A' : 'B').buffer }),
    });
    const pipeline = new ManuscriptPipeline({
      packageProvider: (kind) => {
        requested.push(kind);
        return registry.acquire(kind);
      },
    });
    const bytes = encodeManuscript(DOCS[0]);
    pipeline.feed(bytes);
    await tick();
    await tick();
    pipeline.end();
    assert.deepEqual(requested, ['A']);
    assert.equal(registry.ledger.some((e) => e.kind === 'B'), false);
  });

  await test('包体积与约定不符时拒绝并记录 size-mismatch', async () => {
    // 结构合法（魔数/清单可回读）但总长 7000 != 约定 7168，以精确命中体积校验分支。
    const wrongSizePkg = buildPackage('A', 7000);
    assert.equal(wrongSizePkg.length, 7000);
    parsePackage(wrongSizePkg, 'A'); // 前置解析本身应通过
    const registry = new PackageRegistry({
      urls: { A: 'a.pkg', B: 'b.pkg' },
      fetchImpl: async () => ({ ok: true, arrayBuffer: async () => wrongSizePkg.buffer }),
    });
    await assert.rejects(() => registry.acquire('A'), /体积/);
    assert.equal(registry.ledger[0].status, 'size-mismatch');
  });

  // -------------------------------------------------------------------------
  // 汇总
  // -------------------------------------------------------------------------

  console.log(`\n════════════════════════════════════════`);
  console.log(`单元/边界测试：${passed} 通过，${failed} 失败`);
  if (failed > 0) {
    console.error('失败用例：');
    for (const f of failures) console.error(`  - ${f.name}: ${f.err && f.err.message}`);
    process.exit(1);
  }
  console.log('全部通过。');
}

main().catch((err) => {
  console.error('测试运行器异常:', err);
  process.exit(2);
});
