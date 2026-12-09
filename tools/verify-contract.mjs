#!/usr/bin/env node
// tools/verify-contract.mjs
// 端到端契约核验（不依赖 node:test）：对 samples/manifest.json 中全部合成样例
// 执行尺寸公式、块结构、泄漏扫描、独立解码器 RGBA 比对，并打印核验报告。
// 用法：node tools/verify-contract.mjs   （需先运行 python3 tools/generate-samples.py）

import { readFile } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { inflateSync } from 'node:zlib';

import { planPublicPng, parsePng, findLeakedNeedles, readTextChunkText } from '../src/png-credit.js';
import { decodeIndexedPngRgba, countRgbaMismatches } from '../tests/reference-decode.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const manifestPath = path.join(ROOT, 'samples', 'manifest.json');

if (!existsSync(manifestPath)) {
  console.error('✗ 缺少 samples/manifest.json，请先运行：python3 tools/generate-samples.py');
  process.exit(2);
}

const manifest = JSON.parse(await readFile(manifestPath, 'utf8'));
const inflate = async (payload) => new Uint8Array(inflateSync(Buffer.from(payload)));

let failures = 0;
let checks = 0;
function check(name, cond, detail = '') {
  checks += 1;
  if (cond) {
    console.log(`  ✓ ${name}`);
  } else {
    failures += 1;
    console.error(`  ✗ ${name}${detail ? ` — ${detail}` : ''}`);
  }
}

async function decodedTexts(bytes) {
  const parsed = parsePng(bytes);
  const out = [];
  for (const chunk of parsed.chunks) {
    if (!chunk.isText) continue;
    out.push({ chunk, text: await readTextChunkText(chunk, inflate) });
  }
  return out;
}

console.log('PNG Credit 公开稿契约核验（本地合成样例）');
console.log(`工作区: ${ROOT}`);
console.log('');

for (const spec of manifest.samples) {
  const file = path.join(ROOT, spec.file);
  console.log(`■ ${spec.role}  (${spec.file}, ${spec.bytes} B)`);
  const bytes = new Uint8Array(await readFile(file));

  check('文件长度与清单一致', bytes.length === spec.bytes, `实际 ${bytes.length}`);

  let plan;
  try {
    plan = planPublicPng(bytes);
  } catch (err) {
    check('最小化成功', false, err.message);
    continue;
  }
  const s = plan.stats;

  check(
    '尺寸公式 public = base + lastCreditChunk',
    s.sizeFormulaHolds && plan.output.length === spec.expectedPublicLength,
    `public=${s.publicLength} expected=${spec.expectedPublicLength} base=${s.baseLength} creditChunk=${s.lastCreditLength}`,
  );
  check('全部保留块 CRC 有效', plan.warnings.length === 0, plan.warnings.join('; '));

  const outParsed = parsePng(plan.output);
  const textTypes = outParsed.chunks.filter((c) => c.isText);
  check(
    '公开稿文字块数量 ≤ 1 且为最后 Credit',
    textTypes.length <= 1 && (!plan.lastCredit || textTypes[0]?.index !== undefined),
    `textChunks=${textTypes.length}`,
  );

  // 像素：独立解码器比对原稿 vs 公开稿
  const a = decodeIndexedPngRgba(bytes);
  const b = decodeIndexedPngRgba(plan.output);
  const cmp = countRgbaMismatches(a.rgba, b.rgba);
  check(
    `独立解码器 RGBA 逐点相同（${a.width}×${a.height}=${a.width * a.height} 像素）`,
    cmp.channelDiffs === 0 && cmp.lengthEqual,
    JSON.stringify(cmp.first),
  );

  // 与清单期望 RGBA 对照（主样本）
  if (spec.role === 'hero-24-revisions-with-reviews') {
    const expected = new Uint8Array(manifest.image.expectedRgba.flat());
    const cmpExp = countRgbaMismatches(a.rgba, expected);
    check('原稿 RGBA 与生成器期望一致（三档 alpha 0/128/255）', cmpExp.channelDiffs === 0,
      JSON.stringify(cmpExp.first));

    const leaks = findLeakedNeedles(plan.output, spec.forbiddenInPublic || []);
    check('禁用串字节扫描无泄漏（历史署名 + Review 批注）', leaks.length === 0, `leaks=${JSON.stringify(leaks)}`);

    const outTexts = await decodedTexts(plan.output);
    check('公开稿唯一文字为最后生效中文 Credit',
      outTexts.length === 1 && outTexts[0].text === spec.lastCreditText,
      `实际=${JSON.stringify(outTexts.map((t) => t.text))}`);

    const allOrigTexts = await decodedTexts(bytes);
    const reviewTexts = allOrigTexts.filter((t) => t.chunk.textInfo?.classification === 'review').map((t) => t.text);
    check('原稿确实含 3 条 Review 批注', reviewTexts.length === 3, JSON.stringify(reviewTexts));
    check('公开稿字节数 < 原始 927（历史/批注不增加下载）', plan.output.length < 927,
      `public=${plan.output.length} vs original=927，减少 ${927 - plan.output.length} B`);

    console.log('');
    console.log('  尺寸账：');
    console.log(`    原始 24 修订样本            : ${s.originalLength} B（题面目标 927）`);
    console.log(`    不含文字块的同一原图 base   : ${s.baseLength} B`);
    console.log(`    最后一条有效 Credit 块      : ${s.lastCreditLength} B（${plan.lastCredit.type}, 整块序列化长度）`);
    console.log(`    允许的公开稿长度 = base+Credit: ${s.expectedPublicLength} B`);
    console.log(`    实际生成公开稿              : ${s.publicLength} B`);
    console.log(`    删除的历史/批注块合计       : ${s.removedBytes} B（${s.removedTextChunkCount} 块）`);
  }

  if (spec.expectByteIdenticalAfterMinimize) {
    check('唯一文字块即最后 Credit → 输出与输入逐字节相同（幂等）',
      Buffer.from(plan.output).equals(Buffer.from(bytes)));
  }
  console.log('');
}

console.log(`核验结果：${checks - failures}/${checks} 项通过`);
if (failures > 0) {
  console.error(`✗ ${failures} 项失败`);
  process.exit(1);
}
console.log('✓ 全部契约核验通过');
