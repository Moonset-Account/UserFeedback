// tests/core.test.mjs
// Node 侧真实测试：核心解析/重组、927 字节契约、边界样例、防御性篡改、性能。
// 运行前提：先执行 `python3 tools/generate-samples.py`（或 `bash tools/run-checks.sh`）。

import { test, describe, before } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';
import { inflateSync } from 'node:zlib';

import {
  crc32,
  parsePng,
  planPublicPng,
  minimizePng,
  findLeakedNeedles,
  classifyKeyword,
  readTextChunkText,
} from '../src/png-credit.js';
import { decodeIndexedPngRgba, countRgbaMismatches } from './reference-decode.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..');
const SAMPLES_DIR = path.join(ROOT, 'samples');
const MANIFEST_PATH = path.join(SAMPLES_DIR, 'manifest.json');

if (!existsSync(MANIFEST_PATH)) {
  console.error('\n[tests] 缺少 samples/manifest.json。请先运行：python3 tools/generate-samples.py\n');
  process.exit(1);
}

const manifest = JSON.parse(await readFile(MANIFEST_PATH, 'utf8'));

async function readSample(relPath) {
  return new Uint8Array(await readFile(path.join(ROOT, relPath)));
}

const inflate = async (payload) => new Uint8Array(inflateSync(Buffer.from(payload)));

async function decodedTextEntries(parsed) {
  const entries = [];
  for (const chunk of parsed.chunks) {
    if (!chunk.isText) continue;
    const text = await readTextChunkText(chunk, inflate);
    entries.push({
      index: chunk.index,
      type: chunk.type,
      keyword: chunk.textInfo?.keyword ?? null,
      classification: chunk.textInfo?.classification ?? null,
      compressed: Boolean(chunk.textInfo?.compressed),
      text,
    });
  }
  return entries;
}

function sha256(bytes) {
  return createHash('sha256').update(bytes).digest('hex');
}

function makeChunk(type, data) {
  const typeBytes = new TextEncoder().encode(type);
  const out = new Uint8Array(12 + data.length);
  const view = new DataView(out.buffer);
  view.setUint32(0, data.length);
  out.set(typeBytes, 4);
  out.set(data, 8);
  const crc = crc32(out, 4, 8 + data.length); // 覆盖 type + data
  view.setUint32(8 + data.length, crc);
  return out;
}

function concatBytes(parts) {
  const total = parts.reduce((s, p) => s + p.length, 0);
  const out = new Uint8Array(total);
  let off = 0;
  for (const p of parts) { out.set(p, off); off += p.length; }
  return out;
}

let hero;
let basePng;

before(async () => {
  hero = await readSample('samples/proof-24rev-927.png');
  basePng = await readSample('samples/sample-no-text.png');
});

/* ---------------- 基础单元 ---------------- */

describe('CRC32 与关键字分类', () => {
  test('CRC-32/ISO-HDLC 已知向量 123456789', () => {
    assert.equal(crc32(new TextEncoder().encode('123456789')), 0xcbf43926);
  });

  test('classifyKeyword 归一化', () => {
    assert.equal(classifyKeyword('Credit'), 'credit');
    assert.equal(classifyKeyword('  credit '), 'credit');
    assert.equal(classifyKeyword('CREDIT'), 'credit');
    assert.equal(classifyKeyword('Review'), 'review');
    assert.equal(classifyKeyword('review'), 'review');
    assert.equal(classifyKeyword('Copyright'), 'other');
    assert.equal(classifyKeyword(''), 'other');
  });
});

/* ---------------- 主样本：927 字节 / 24 修订 / 三档 alpha / 两段 IDAT ---------------- */

describe('主样本 proof-24rev-927.png', () => {
  test('文件精确为 927 字节，清单哈希与磁盘一致', async () => {
    assert.equal(hero.length, manifest.heroTargetBytes);
    const heroMeta = manifest.samples.find((s) => s.role === 'hero-24-revisions-with-reviews');
    assert.equal(heroMeta.bytes, 927);
    assert.equal(sha256(hero), heroMeta.sha256);
    for (const spec of manifest.samples) {
      const bytes = await readSample(spec.file);
      assert.equal(bytes.length, spec.bytes, `${spec.file} 长度`);
      assert.equal(sha256(bytes), spec.sha256, `${spec.file} sha256`);
    }
  });

  test('PNG 结构：签名、两段 IDAT、IEND 在末尾、所有块 CRC 正确', () => {
    const parsed = parsePng(hero);
    assert.deepEqual(
      Array.from(hero.subarray(0, 8)),
      [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a],
    );
    const types = parsed.chunks.map((c) => c.type);
    assert.deepEqual(types.slice(0, 5), ['IHDR', 'PLTE', 'tRNS', 'IDAT', 'IDAT']);
    assert.equal(types[types.length - 1], 'IEND');
    assert.equal(parsed.chunks.filter((c) => c.type === 'IDAT').length, 2);
    assert.ok(parsed.chunks.every((c) => c.crcValid), parsed.warnings.join(' | '));
    assert.equal(parsed.warnings.length, 0);
  });

  test('时间线：恰好 24 条 Credit、3 条 Review；最后 Credit 为压缩中文 iTXt', async () => {
    const parsed = parsePng(hero);
    const credits = parsed.chunks.filter((c) => c.textInfo?.classification === 'credit');
    const reviews = parsed.chunks.filter((c) => c.textInfo?.classification === 'review');
    assert.equal(credits.length, 24);
    assert.equal(reviews.length, 3);

    const lastCredit = credits.at(-1);
    assert.equal(lastCredit.type, 'iTXt');
    assert.equal(lastCredit.textInfo.compressed, true);
    const lastText = await readTextChunkText(lastCredit, inflate);
    assert.equal(lastText, manifest.contract.lastCreditText);
    assert.match(lastText, /[一-鿿]/); // 含中文署名

    // 第 12 条是较早的中文压缩 iTXt（历史，必须被删除）
    const firstChinese = credits[11];
    assert.equal(firstChinese.type, 'iTXt');
    const firstText = await readTextChunkText(firstChinese, inflate);
    assert.equal(firstText, '校样署名r12·林安');
    assert.notEqual(firstText, lastText);

    // 清单时间线顺序与解析结果一致（Review 也占一个时间线槽位）
    const timeline = manifest.timeline;
    assert.equal(timeline.length, 27);
    assert.equal(timeline.filter((t) => t.role === 'credit').length, 24);
    assert.equal(timeline.filter((t) => t.role === 'review').length, 3);
    // 第 24 次修订（最后生效 Credit）是时间线最后一条；三个 Review 穿插在第 4/14/21 槽
    assert.equal(timeline.at(-1).role, 'credit');
    assert.equal(timeline.at(-1).revision, 24);
    assert.deepEqual(
      timeline.filter((t) => t.role === 'review').map((t) => t.review),
      [1, 2, 3],
    );
    assert.equal(timeline[3].role, 'review'); // R1 位于第 4 槽
  });

  test('尺寸契约：公开稿 == 无文字原图 + 最后 Credit 块', () => {
    const plan = planPublicPng(hero);
    const s = plan.stats;
    assert.equal(s.originalLength, 927);
    assert.equal(s.baseLength, basePng.length);
    assert.equal(s.baseLength, manifest.contract.baseLength);
    assert.equal(s.lastCreditLength, manifest.contract.lastCreditChunk.serializedLength);
    assert.equal(s.expectedPublicLength, manifest.contract.expectedHeroPublicLength);
    assert.equal(plan.output.length, s.expectedPublicLength);
    assert.ok(s.sizeFormulaHolds);
    assert.equal(plan.output.length, s.baseLength + s.lastCreditLength);
    assert.ok(plan.output.length < 927, '删除历史与批注后必须更小');

    const outParsed = parsePng(plan.output);
    assert.deepEqual(
      outParsed.chunks.map((c) => c.type),
      ['IHDR', 'PLTE', 'tRNS', 'IDAT', 'IDAT', 'iTXt', 'IEND'],
    );
    // 保留的 Credit 块与原文件中的整块字节逐字节相同
    const outCredit = outParsed.chunks.find((c) => c.type === 'iTXt');
    const lc = plan.lastCredit;
    assert.deepEqual(
      Array.from(plan.output.subarray(outCredit.start, outCredit.end)),
      Array.from(hero.subarray(lc.start, lc.end)),
    );
    // 两个 IDAT 段原样保留
    const outIdat = outParsed.chunks.filter((c) => c.type === 'IDAT');
    const inIdat = parsePng(hero).chunks.filter((c) => c.type === 'IDAT');
    assert.equal(outIdat.length, 2);
    for (let i = 0; i < 2; i += 1) {
      assert.deepEqual(
        Array.from(plan.output.subarray(outIdat[i].start, outIdat[i].end)),
        Array.from(hero.subarray(inIdat[i].start, inIdat[i].end)),
      );
    }
  });

  test('数据最小化：历史署名与 Review 文本不出现在公开稿（字节层 + 解码层）', async () => {
    const plan = planPublicPng(hero);
    const forbidden = manifest.samples[0].forbiddenInPublic;
    assert.deepEqual(findLeakedNeedles(plan.output, forbidden), []);

    const entries = await decodedTextEntries(parsePng(plan.output));
    assert.equal(entries.length, 1);
    assert.equal(entries[0].classification, 'credit');
    assert.equal(entries[0].text, manifest.contract.lastCreditText);
    for (const bad of forbidden) {
      assert.ok(!entries.some((e) => e.text && e.text.includes(bad)), `解码后仍含禁用串：${bad}`);
    }
  });

  test('像素等价：独立解码器下原稿 vs 公开稿 RGBA 逐点相同，且等于清单期望', () => {
    const decodedOriginal = decodeIndexedPngRgba(hero);
    const plan = planPublicPng(hero);
    const decodedPublic = decodeIndexedPngRgba(plan.output);

    assert.equal(decodedOriginal.width, 8);
    assert.equal(decodedOriginal.height, 8);
    const cmp = countRgbaMismatches(decodedOriginal.rgba, decodedPublic.rgba);
    assert.equal(cmp.channelDiffs, 0, `原稿/公开稿 RGBA 不一致：${JSON.stringify(cmp.first)}`);
    assert.ok(cmp.lengthEqual);

    const expected = new Uint8Array(manifest.image.expectedRgba.flat());
    const cmpExpected = countRgbaMismatches(decodedOriginal.rgba, expected);
    assert.equal(cmpExpected.channelDiffs, 0, `与清单期望 RGBA 不一致：${JSON.stringify(cmpExpected.first)}`);

    const alphaTiers = new Set();
    for (let p = 0; p < 64; p += 1) alphaTiers.add(decodedOriginal.rgba[p * 4 + 3]);
    assert.deepEqual([...alphaTiers].sort((a, b) => a - b), [0, 128, 255]);
  });

  test('幂等：公开稿再次最小化得到完全相同的字节', () => {
    const once = planPublicPng(hero).output;
    const twice = minimizePng(once);
    assert.ok(Buffer.from(twice).equals(Buffer.from(once)));
  });
});

/* ---------------- 边界样例 ---------------- */

describe('边界样例集合', () => {
  const boundaryRoles = [
    'base-image-without-text-chunks',
    'single-plain-credit',
    'credit-followed-by-review',
    'single-uncompressed-itxt-chinese',
    'lowercase-credit-keyword',
  ];

  for (const role of boundaryRoles) {
    const spec = manifest.samples.find((s) => s.role === role);
    test(`[${role}] 尺寸公式与像素等价`, async () => {
      assert.ok(spec, `清单缺少样例 ${role}`);
      const bytes = await readSample(spec.file);
      const plan = planPublicPng(bytes);
      assert.equal(plan.output.length, spec.expectedPublicLength);
      assert.equal(plan.stats.baseLength, manifest.contract.baseLength);

      const a = decodeIndexedPngRgba(bytes);
      const b = decodeIndexedPngRgba(plan.output);
      const cmp = countRgbaMismatches(a.rgba, b.rgba);
      assert.equal(cmp.channelDiffs, 0, `像素不一致：${JSON.stringify(cmp.first)}`);

      if (spec.expectByteIdenticalAfterMinimize) {
        assert.ok(Buffer.from(plan.output).equals(Buffer.from(bytes)), '唯一文字块即最后 Credit 时应原样输出');
      }
    });
  }

  test('无文字块：creditCount=0 且输出与输入逐字节相同', async () => {
    const plan = planPublicPng(basePng);
    assert.equal(plan.stats.creditRevisionCount, 0);
    assert.equal(plan.stats.reviewChunkCount, 0);
    assert.equal(plan.lastCredit, null);
    assert.equal(plan.output.length, basePng.length);
    assert.ok(Buffer.from(plan.output).equals(Buffer.from(basePng)));
  });

  test('Credit 后紧跟 Review：仍选中 Credit，Review 被删除且块序正确', async () => {
    const bytes = await readSample('samples/sample-review-after-credit.png');
    const plan = planPublicPng(bytes);
    assert.equal(plan.stats.creditRevisionCount, 1);
    assert.equal(plan.stats.reviewChunkCount, 1);
    assert.equal(plan.lastCredit.textInfo.keyword, 'Credit');

    const outParsed = parsePng(plan.output);
    assert.deepEqual(
      outParsed.chunks.map((c) => c.type),
      ['IHDR', 'PLTE', 'tRNS', 'IDAT', 'IDAT', 'tEXt', 'IEND'],
    );
    const entries = await decodedTextEntries(outParsed);
    assert.equal(entries.length, 1);
    assert.equal(entries[0].text, 'r-final-before-review');
  });

  test('未压缩 iTXt 中文可直接解码并原样保留', async () => {
    const bytes = await readSample('samples/sample-itxt-uncompressed.png');
    const plan = planPublicPng(bytes);
    const entry = (await decodedTextEntries(parsePng(plan.output)))[0];
    assert.equal(entry.compressed, false);
    assert.equal(entry.text, 'Credit：未压缩国际文字署名｜边界样例（中文 UTF-8）');
  });
});

/* ---------------- 防御性 / 异常输入 ---------------- */

describe('防御性输入处理', () => {
  test('非 PNG 字节抛出明确错误', () => {
    assert.throws(() => planPublicPng(new Uint8Array([1, 2, 3, 4, 5, 6, 7, 8])), /PNG 签名/);
  });

  test('过短输入抛出明确错误', () => {
    assert.throws(() => planPublicPng(new Uint8Array([0x89, 0x50])), /过短|PNG/);
  });

  test('截断的 PNG 抛出结构错误', () => {
    assert.throws(() => planPublicPng(hero.subarray(0, 120)), /截断|IEND|结构/);
  });

  test('篡改“将被删除的 Review”数据：CRC 失败但重组仍满足契约', () => {
    const parsed = parsePng(hero);
    const review = parsed.chunks.find((c) => c.textInfo?.classification === 'review');
    assert.ok(review);
    const tampered = new Uint8Array(hero);
    tampered[review.dataOffset + review.dataLength - 1] ^= 0xff; // 翻转 Review 文本末字节
    const plan = planPublicPng(tampered); // Review 不在保留集合，不触发 CRC 拒绝
    assert.equal(plan.output.length, manifest.contract.expectedHeroPublicLength);
    const cmp = countRgbaMismatches(
      decodeIndexedPngRgba(tampered).rgba,
      decodeIndexedPngRgba(plan.output).rgba,
    );
    assert.equal(cmp.channelDiffs, 0);
  });

  test('篡改“保留的最后 Credit”数据：拒绝生成公开稿', () => {
    const parsed = parsePng(hero);
    const lastCredit = parsed.chunks.filter((c) => c.textInfo?.classification === 'credit').at(-1);
    const tampered = new Uint8Array(hero);
    // 翻转压缩载荷末字节：关键字/结构不变（仍被选为最后 Credit），但 PNG CRC 失配
    tampered[lastCredit.dataOffset + lastCredit.dataLength - 1] ^= 0xff;
    assert.throws(() => planPublicPng(tampered), /CRC/);
  });

  test('篡改 IHDR：保留块 CRC 失败时拒绝重组', () => {
    const tampered = new Uint8Array(hero);
    const ihdr = parsePng(hero).chunks[0];
    tampered[ihdr.dataOffset + 0] ^= 0x80; // 改宽度首字节
    assert.throws(() => planPublicPng(tampered), /CRC/);
  });

  test('未知文字块（如关键字 X-Logo）在公开稿中被移除（尺寸白名单）', () => {
    const parsed = parsePng(basePng);
    const preIend = basePng.subarray(0, basePng.length - 12); // 去掉末尾 IEND 整块
    const unknown = makeChunk('tEXt', new TextEncoder().encode('X-Logo\0unknown vendor text'));
    const iend = makeChunk('IEND', new Uint8Array(0));
    const custom = concatBytes([preIend, unknown, iend]);
    const plan = planPublicPng(custom);
    assert.equal(plan.stats.creditRevisionCount, 0);
    assert.equal(plan.output.length, basePng.length); // 无 Credit：只保留图像原图
    assert.deepEqual(parsePng(plan.output).chunks.map((c) => c.type),
      ['IHDR', 'PLTE', 'tRNS', 'IDAT', 'IDAT', 'IEND']);
  });
});

/* ---------------- 性能 ---------------- */

describe('性能（前端解析/重组量级）', () => {
  test('927 字节样本 planPublicPng 单次 < 100ms', () => {
    const t0 = performance.now();
    for (let i = 0; i < 100; i += 1) planPublicPng(hero);
    const avg = (performance.now() - t0) / 100;
    assert.ok(avg < 50, `平均 ${avg.toFixed(2)}ms 超过阈值`);
  });

  test('2200 个文字块压力下线性处理并正确选中最后 Credit（< 1s）', () => {
    const preIend = basePng.subarray(0, basePng.length - 12);
    const parts = [preIend];
    const N = 2000;
    for (let i = 1; i <= N; i += 1) {
      parts.push(makeChunk('tEXt', new TextEncoder().encode(`Credit\0stress-r${i}`)));
      if (i % 100 === 0) {
        parts.push(makeChunk('tEXt', new TextEncoder().encode(`Review\0stress-review-${i}`)));
      }
    }
    parts.push(makeChunk('IEND', new Uint8Array(0)));
    const big = concatBytes(parts);

    const t0 = performance.now();
    const plan = planPublicPng(big);
    const elapsed = performance.now() - t0;

    assert.equal(plan.stats.creditRevisionCount, N);
    assert.equal(plan.stats.reviewChunkCount, 20);
    assert.equal(plan.lastCredit.textInfo.text, `stress-r${N}`);
    assert.ok(plan.stats.sizeFormulaHolds);
    assert.deepEqual(parsePng(plan.output).chunks.map((c) => c.type),
      ['IHDR', 'PLTE', 'tRNS', 'IDAT', 'IDAT', 'tEXt', 'IEND']);
    assert.ok(elapsed < 1000, `2200 块处理耗时 ${elapsed.toFixed(1)}ms 超过 1000ms`);
    console.log(`[perf] ${big.length} 字节 / 2220 文字块，重组耗时 ${elapsed.toFixed(2)}ms`);
  });
});
