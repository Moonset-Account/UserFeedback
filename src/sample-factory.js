// src/sample-factory.js
// 零依赖的浏览器内合成样例工厂（仅在 samples/manifest.json 不可用时作为兜底）。
// 与 tools/generate-samples.py 保持同一结构契约：8×8 索引色、三档 alpha、两段 IDAT、
// 24 条 Credit（含压缩中文 iTXt 末条）+ 3 条 Review，主样本按 927 字节目标求解填充。
// 压缩使用浏览器内置 CompressionStream（zlib 包装）；不联网、不读取任何外部资源。
// 注意：权威测试（Node / 浏览器测试页）使用 Python 生成器落盘的确定性样例。

import { crc32 } from './png-credit.js';

const PNG_SIGNATURE = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
const TARGET = 927;

const PALETTE_RGB = [[220, 30, 60], [20, 160, 90], [30, 80, 220]];
const TRNS_ALPHA = [0, 128, 255];
const GRID = [
  '00112200', '01112210', '11222211', '12222221',
  '12222221', '11222211', '01112210', '00112200',
];

const FINAL_CREDIT = 'Credit：最终署名｜视觉组 林安（第24次生效）';
const FIRST_CHINESE = '校样署名r12·林安';
const REVIEW_TEXTS = ['RV-note-1', 'RV-note-2', 'RV-note-3'];
const REV23_PREFIX = 'r23-history-pad-marker';

const NUL = String.fromCharCode(0);
const encoder = new TextEncoder();
const decoder = new TextDecoder('latin1');

function chunk(type, data) {
  const typeBytes = encoder.encode(type);
  const out = new Uint8Array(12 + data.length);
  const view = new DataView(out.buffer);
  view.setUint32(0, data.length);
  out.set(typeBytes, 4);
  out.set(data, 8);
  view.setUint32(8 + data.length, crc32(out, 4, 8 + data.length));
  return out;
}

function concat(parts) {
  const total = parts.reduce((s, p) => s + p.length, 0);
  const out = new Uint8Array(total);
  let off = 0;
  for (const p of parts) { out.set(p, off); off += p.length; }
  return out;
}

async function zlibCompress(bytes) {
  const stream = new Blob([bytes]).stream().pipeThrough(new CompressionStream('deflate'));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

function textChunk(keyword, text) {
  const kw = encoder.encode(keyword); // 关键字均为 ASCII
  const tb = encoder.encode(text);   // tEXt 样例值均为 ASCII
  return chunk('tEXt', concat([kw, encoder.encode(NUL), tb]));
}

async function itxtChunk(keyword, text) {
  const kw = encoder.encode(keyword);
  const textBytes = encoder.encode(text);
  const payload = await zlibCompress(textBytes);
  const lang = encoder.encode('zh');
  const empty = new Uint8Array(0);
  const data = concat([
    kw, encoder.encode(NUL),
    new Uint8Array([1, 0]), // compression flag=1, method=0
    lang, encoder.encode(NUL),
    empty, encoder.encode(NUL),
    payload,
  ]);
  return chunk('iTXt', data);
}

function imagePreIendChunks(compressedIdat) {
  const ihdr = new Uint8Array(13);
  const v = new DataView(ihdr.buffer);
  v.setUint32(0, 8); v.setUint32(4, 8);
  ihdr[8] = 8; ihdr[9] = 3; ihdr[10] = 0; ihdr[11] = 0; ihdr[12] = 0;

  const plte = new Uint8Array(9);
  PALETTE_RGB.forEach((rgb, i) => plte.set(rgb, i * 3));
  const trns = new Uint8Array(TRNS_ALPHA);

  const split = Math.max(1, Math.floor(compressedIdat.length / 2));
  return [
    chunk('IHDR', ihdr),
    chunk('PLTE', plte),
    chunk('tRNS', trns),
    chunk('IDAT', compressedIdat.subarray(0, split)),
    chunk('IDAT', compressedIdat.subarray(split)),
  ];
}

async function buildImageParts() {
  const raw = [];
  for (const row of GRID) {
    raw.push(new Uint8Array([0]));
    for (const ch of row) raw.push(new Uint8Array([Number(ch)]));
  }
  const rawBytes = concat(raw);
  const idat = await zlibCompress(rawBytes);
  return imagePreIendChunks(idat);
}

// 时间线定义：[role, revision/review, value, note, kind]
const TIMELINE_DEF = [
  ['credit', 1, 'r01', '首次普通文字署名（初始稿）', 'tEXt'],
  ['credit', 2, 'r02', '第 2 次普通署名', 'tEXt'],
  ['credit', 3, 'r03', '第 3 次普通署名', 'tEXt'],
  ['review', 1, REVIEW_TEXTS[0], '内部 Review 批注 1：裁切与出血检查（不公开）', 'tEXt'],
  ['credit', 4, 'r04', '第 4 次：字体子集更新', 'tEXt'],
  ['credit', 5, 'r05', '第 5 次：色彩配置检查', 'tEXt'],
  ['credit', 6, 'r06', '第 6 次：8×8 索引校样导出', 'tEXt'],
  ['credit', 7, 'r07', '第 7 次：三档 alpha 核验', 'tEXt'],
  ['credit', 8, 'r08', '第 8 次：修复后重新导出', 'tEXt'],
  ['credit', 9, 'r09', '第 9 次：归档元数据追加', 'tEXt'],
  ['credit', 10, 'r10', '第 10 次：等待批注', 'tEXt'],
  ['credit', 11, 'r11', '第 11 次：国际署名之前', 'tEXt'],
  ['credit', 12, FIRST_CHINESE, '第 12 次：首条压缩国际文字署名（中文）', 'iTXt'],
  ['review', 2, REVIEW_TEXTS[1], '内部 Review 批注 2：中文署名措辞待最终确认（不公开）', 'tEXt'],
  ['credit', 13, 'r13', '第 13 次：国际署名草稿', 'tEXt'],
  ['credit', 14, 'r14', '第 14 次：UTF-8 措辞核验', 'tEXt'],
  ['credit', 15, 'r15', '第 15 次：启用 iTXt 压缩', 'tEXt'],
  ['credit', 16, 'r16', '第 16 次：块顺序检查', 'tEXt'],
  ['credit', 17, 'r17', '第 17 次：关注下载体积', 'tEXt'],
  ['credit', 18, 'r18', '第 18 次：历史保留在归档', 'tEXt'],
  ['review', 3, REVIEW_TEXTS[2], '内部 Review 批注 3：批注不得进入公开 PNG（不公开）', 'tEXt'],
  ['credit', 19, 'r19', '第 19 次：最终措辞待定', 'tEXt'],
  ['credit', 20, 'r20', '第 20 次：负责人签批', 'tEXt'],
  ['credit', 21, 'r21', '第 21 次：准备公开渠道', 'tEXt'],
  ['credit', 22, 'r22', '第 22 次：稍后清除旧署名', 'tEXt'],
  ['credit', 23, '__PAD23__', '第 23 次：最后一条普通署名（长度校准填充，随历史块删除）', 'tEXt'],
  ['credit', 24, FINAL_CREDIT, '第 24 次：最终生效 Credit（含中文，压缩 iTXt）', 'iTXt'],
];

async function buildEventBlocks(pad) {
  const blocks = [];
  const timeline = [];
  for (const [role, num, value0, note, kind] of TIMELINE_DEF) {
    let value = value0;
    if (value0 === '__PAD23__') value = REV23_PREFIX + ' '.repeat(pad);
    let block;
    if (kind === 'iTXt') block = await itxtChunk('Credit', value);
    else if (role === 'review') block = textChunk('Review', value);
    else block = textChunk('Credit', value);
    blocks.push(block);
    timeline.push({
      order: timeline.length + 1, role,
      ...(role === 'credit' ? { revision: num } : { review: num }),
      kind, keyword: role === 'review' ? 'Review' : 'Credit', text: value, note,
      compressed: kind === 'iTXt',
    });
  }
  return { blocks, timeline };
}

function countChunkSerialized(png) {
  // 返回块类型/长度列表（用于计算 lastCreditChunk 长度）
  const list = [];
  let off = 8;
  while (off + 8 <= png.length) {
    const len = new DataView(png.buffer, png.byteOffset + off, 4).getUint32(0);
    const type = decoder.decode(png.subarray(off + 4, off + 8));
    const end = off + 12 + len;
    list.push({ type, serializedLength: end - off });
    off = end;
    if (type === 'IEND') break;
  }
  return list;
}

/** 构建浏览器兜底清单与主样本字节。 */
export async function buildBrowserManifest() {
  const imageParts = await buildImageParts();
  const iend = chunk('IEND', new Uint8Array(0));

  // 第一次以 pad=0 组装，求解 927 目标的空格填充数。
  const zero = await buildEventBlocks(0);
  const s0 = concat([PNG_SIGNATURE, ...imageParts, ...zero.blocks, iend]).length;
  const pad = Math.max(0, TARGET - s0);

  const built = await buildEventBlocks(pad);
  const hero = concat([PNG_SIGNATURE, ...imageParts, ...built.blocks, iend]);

  const base = concat([PNG_SIGNATURE, ...imageParts, iend]);
  const heroChunks = countChunkSerialized(hero);
  const lastCreditLen = [...heroChunks].reverse().find((c) => c.type === 'iTXt').serializedLength;
  const expectedPublic = base.length + lastCreditLen;

  const spec = {
    file: 'samples/proof-24rev-927.png',
    bytes: hero.length,
    role: 'hero-24-revisions-with-reviews',
    creditRevisions: 24,
    reviewChunks: 3,
    idatSegments: 2,
    expectedPublicLength: expectedPublic,
    lastCreditText: FINAL_CREDIT,
    forbiddenInPublic: [...REVIEW_TEXTS, REV23_PREFIX, FIRST_CHINESE],
    __bytes: hero,
    __browserFactory: true,
    __target927: hero.length === TARGET,
  };

  return {
    schemaVersion: 1,
    generator: 'src/sample-factory.js (browser fallback)',
    heroTargetBytes: TARGET,
    heroSizePadBytes: pad,
    image: { width: 8, height: 8, bitDepth: 8, colorType: 3, alphaTiersPresent: [0, 128, 255], grid: GRID },
    contract: { baseLength: base.length, lastCreditChunk: { serializedLength: lastCreditLen }, lastCreditText: FINAL_CREDIT, expectedHeroPublicLength: expectedPublic },
    samples: [spec],
    timeline: built.timeline,
    __baseBytes: base,
  };
}
