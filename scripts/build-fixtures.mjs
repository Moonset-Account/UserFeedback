#!/usr/bin/env node
// 生成全部随题合成夹具（确定性、可重复运行）：
//   internal/drafts/jia.txt|yi.txt   合成原稿（含唯一私有标记，用于泄漏检测）
//   internal/maps/build-a.map.json   构建 A 的定位资料，文件恰好 1024 字节
//   internal/maps/build-b.map.json   构建 B 的定位资料，文件恰好 1024 字节
//   internal/fixtures/reports-37.json 37 条乱序+重复报告（数组顺序=到达顺序）
//
// 只使用 shared/fixture-constants.mjs 中的合成样例；不访问网络。

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  BUILDS,
  LOCATION_ROWS,
  REPLAY_FIXTURE,
  DRAFT_CANARIES,
  reportKey,
  rowKey,
} from '../shared/fixture-constants.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const INTERNAL = path.join(ROOT, 'internal');

function ensureDir(dir) {
  fs.mkdirSync(dir, { recursive: true });
}

function writeFile(rel, content) {
  const abs = path.join(ROOT, rel);
  ensureDir(path.dirname(abs));
  fs.writeFileSync(abs, content);
  return abs;
}

// 确定性 PRNG（mulberry32）。
function mulberry32(seed) {
  let a = seed >>> 0;
  return function next() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function shuffle(items, rand) {
  const arr = [...items];
  for (let i = arr.length - 1; i > 0; i -= 1) {
    const j = Math.floor(rand() * (i + 1));
    [arr[i], arr[j]] = [arr[j], arr[i]];
  }
  return arr;
}

// ---------------------------------------------------------------------------
// 1) 合成原稿：让目录中引用到的稿内行确实包含对应符号，行号自洽。
// ---------------------------------------------------------------------------
function buildDraft(build) {
  // 构造固定 80 行的合成源稿；映射坐标引用的稿内行号上确实放置对应符号，行号自洽。
  const totalLines = 80;
  const lines = new Array(totalLines).fill('');
  const canary = DRAFT_CANARIES[build.id === 'A' ? 0 : 1];
  lines[0] = `# ${build.draftLabel}｜内部稿号 ${build.draftId}｜指纹 ${build.fp}`;
  lines[1] = `# 私有来源正文，禁止进入公开端响应或外发报告｜${canary}`;
  const occupied = new Set([1, 2]);
  for (const row of LOCATION_ROWS) {
    const coord = row[build.id];
    const idx = coord.draftLine - 1;
    if (idx < 0 || idx >= totalLines || occupied.has(coord.draftLine)) {
      throw new Error(`draft ${build.id} anchor line conflict: ${row.symbol}@${coord.draftLine}`);
    }
    lines[idx] = `function ${row.symbol}(job) { return runThumbnailStep('${row.symbol}', job); } // 定位锚点 ${build.draftId}:${coord.draftLine}`;
    occupied.add(coord.draftLine);
  }
  for (let i = 0; i < totalLines; i += 1) {
    if (!lines[i]) lines[i] = `// 合成源稿填充行 ${i + 1}：缩略图管线的普通源文（虚构样例）。`;
  }
  return `${lines.join('\n')}\n`;
}

for (const build of BUILDS) {
  const content = buildDraft(build);
  const abs = writeFile(path.join('internal', 'drafts', build.draftFile), content);
  console.log(`draft written: ${path.relative(ROOT, abs)} (${Buffer.byteLength(content)} bytes)`);
}

// ---------------------------------------------------------------------------
// 2) 定位资料：紧凑短键格式，每份序列化为恰好 1024 字节（用 pad 字段补齐）。
//    短键：e=入口 l=生成行 n=稿内行 s=符号；d=稿号 f=稿文件 fp=指纹。
//    诊断端 normalizeLocationMap() 同时兼容长短键。
// ---------------------------------------------------------------------------
function buildMapJson(build) {
  const rows = LOCATION_ROWS.map((row) => ({
    e: row.entry,
    l: row.generatedLine,
    n: row[build.id].draftLine,
    s: row.symbol,
  }));
  const base = {
    v: 1,
    k: 'thumb-location-map',
    fp: build.fp,
    b: build.id,
    d: build.draftId,
    f: build.draftFile,
    note: 'synthetic location material: coordinates only, no draft body',
    rows,
    pad: '',
  };
  const targetBytes = 1024;
  let text = JSON.stringify(base);
  const baseBytes = Buffer.byteLength(text, 'utf8');
  // "pad":"" 中两个引号之间插入 N 个 ASCII 'p'，精确增加 N 字节。
  const marker = '"pad":""';
  const markerAt = text.indexOf(marker);
  if (markerAt === -1) throw new Error('padding marker not found');
  const insertAt = markerAt + marker.length - 1; // 闭合引号位置，插入点在其之前
  const needed = targetBytes - baseBytes;
  if (needed < 8) throw new Error(`map ${build.id} 内容已超过 1024 字节: ${baseBytes}`);
  const padded = `${text.slice(0, insertAt)}${'p'.repeat(needed)}${text.slice(insertAt)}`;
  const bytes = Buffer.byteLength(padded, 'utf8');
  if (bytes !== targetBytes) throw new Error(`map ${build.id} 字节数 ${bytes} !== ${targetBytes}`);
  JSON.parse(padded);
  return { text: padded, bytes };
}

for (const build of BUILDS) {
  const { text, bytes } = buildMapJson(build);
  const rel = path.join('internal', 'maps', build.mapFile);
  const abs = path.join(ROOT, rel);
  ensureDir(path.dirname(abs));
  // 精确写入 1024 字节 JSON 正文（无尾换行），HTTP Content-Length 与响应体一致。
  fs.writeFileSync(abs, text, 'utf8');
  console.log(`map written:   ${rel} (${bytes} JSON bytes)`);
}

// ---------------------------------------------------------------------------
// 3) 37 条乱序 + 重复报告。
//    16 个不同三元组（8 个入口/行 × A/B），按下列投递次数展开为 37 条，
//    再用固定种子洗牌；并保证到达顺序中 B 的 worker#42 首次出现早于 A 的
//    worker#42（旧线程较晚报错）。
// ---------------------------------------------------------------------------
const headlineAW = { fp: BUILDS[0].fp, entry: 'thumb-worker/renderThumbnail', line: 42 };
const headlineBW = { fp: BUILDS[1].fp, entry: 'thumb-worker/renderThumbnail', line: 42 };
const headlineAM = { fp: BUILDS[0].fp, entry: 'main/renderThumbnail', line: 42 };
const headlineBM = { fp: BUILDS[1].fp, entry: 'main/renderThumbnail', line: 42 };

const occurrence = new Map();
const allTriples = [];
for (const build of BUILDS) {
  for (const row of LOCATION_ROWS) {
    const triple = { fp: build.fp, entry: row.entry, line: row.generatedLine };
    allTriples.push(triple);
    occurrence.set(reportKey(triple), 1);
  }
}
function addCopies(triple, extra) {
  occurrence.set(reportKey(triple), occurrence.get(reportKey(triple)) + extra);
}
addCopies(headlineAW, 4); // 5
addCopies(headlineBW, 4); // 5
addCopies(headlineAM, 2); // 3
addCopies(headlineBM, 2); // 3
const otherTriples = allTriples.filter(
  (t) => ![headlineAW, headlineBW, headlineAM, headlineBM].some((h) => reportKey(h) === reportKey(t)),
);
otherTriples.slice(0, 9).forEach((t) => addCopies(t, 1)); // 9 个变为 2 次

const multiset = [];
for (const triple of allTriples) {
  const count = occurrence.get(reportKey(triple));
  for (let i = 0; i < count; i += 1) multiset.push({ ...triple });
}
if (multiset.length !== REPLAY_FIXTURE.totalRecords) {
  throw new Error(`fixture size ${multiset.length} !== ${REPLAY_FIXTURE.totalRecords}`);
}
const uniqueCount = occurrence.size;
const duplicateDeliveries = multiset.length - uniqueCount;

// 选一个满足叙事顺序的固定种子（生成过程确定性）。
let arrival = null;
let usedSeed = REPLAY_FIXTURE.shuffleSeed;
for (let seed = REPLAY_FIXTURE.shuffleSeed; seed < REPLAY_FIXTURE.shuffleSeed + 200; seed += 1) {
  const candidate = shuffle(multiset, mulberry32(seed));
  const firstA = candidate.findIndex((r) => reportKey(r) === reportKey(headlineAW));
  const firstB = candidate.findIndex((r) => reportKey(r) === reportKey(headlineBW));
  if (firstB >= 0 && firstA >= 0 && firstB < firstA) {
    arrival = candidate;
    usedSeed = seed;
    break;
  }
}
if (!arrival) throw new Error('无法找到满足叙事顺序的洗牌种子');

const fixture = {
  schema: 'thumb-report-replay/v1',
  description: '合成回放：37 条乱序且含重复投递的故障报告；数组顺序即到达顺序。',
  provenance: 'scripts/build-fixtures.mjs 确定性生成；输入仅为随题合成样例。',
  shuffleSeed: usedSeed,
  totalRecords: arrival.length,
  uniqueTriples: uniqueCount,
  duplicateDeliveries,
  narrative: {
    note: 'B 的 thumb-worker/renderThumbnail#42 先到达；A 旧线程同入口同行错误晚到，分别对应原稿乙/甲。',
    firstBWorker42Index: arrival.findIndex((r) => reportKey(r) === reportKey(headlineBW)),
    firstAWorker42Index: arrival.findIndex((r) => reportKey(r) === reportKey(headlineAW)),
  },
  records: arrival,
};

const fixturePath = writeFile(
  path.join('internal', 'fixtures', 'reports-37.json'),
  `${JSON.stringify(fixture, null, 2)}\n`,
);
console.log(`reports:     ${path.relative(ROOT, fixturePath)}`);
console.log(`  records=${arrival.length} unique=${uniqueCount} duplicateDeliveries=${duplicateDeliveries} seed=${usedSeed}`);
console.log(`  first B worker#42 @${fixture.narrative.firstBWorker42Index}; first A worker#42 @${fixture.narrative.firstAWorker42Index}`);
console.log('fixtures generated OK');
