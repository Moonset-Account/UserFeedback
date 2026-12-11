#!/usr/bin/env node
// 静态门禁：校验四个生成包第 42 行为抛错、定位资料字节预算、37 条夹具计数。
// 用法：node scripts/check-generated-lines.mjs（零依赖，只读）。

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { BUILDS, REPLAY_FIXTURE } from '../shared/fixture-constants.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const failures = [];
const ok = (cond, msg) => { if (!cond) failures.push(msg); else console.log(`  ✓ ${msg}`); };

console.log('1) 生成包第 42 行锚点');
const bundles = [
  'web/workers/thumb-a.bundle.js',
  'web/workers/thumb-b.bundle.js',
  'web/mains/main-a.bundle.js',
  'web/mains/main-b.bundle.js',
];
for (const rel of bundles) {
  const lines = fs.readFileSync(path.join(ROOT, rel), 'utf8').split('\n');
  ok(/throw new Error/.test(lines[41] ?? ''), `${rel} 第 42 行是 throw（实际：${(lines[41] ?? '').trim().slice(0, 80)}）`);
}

console.log('2) 定位资料字节预算（每份 ≤1024，合计 ≤2048）');
let total = 0;
for (const b of BUILDS) {
  const abs = path.join(ROOT, 'internal/maps', b.mapFile);
  const bytes = fs.statSync(abs).size;
  total += bytes;
  const doc = JSON.parse(fs.readFileSync(abs, 'utf8'));
  ok(doc.fp === b.fp, `${b.mapFile} 指纹 ${b.fp}`);
  ok(bytes <= 1024, `${b.mapFile} = ${bytes}B ≤ 1024`);
  const w = doc.rows.find((r) => r.e === 'thumb-worker/renderThumbnail' && r.l === 42);
  ok(w && w.n === (b.id === 'A' ? 7 : 11), `${b.mapFile} worker#42 → ${b.draftId}:${b.id === 'A' ? 7 : 11}`);
}
ok(total <= 2048, `两份合计 ${total}B ≤ 2048`);

console.log('3) 37 条回放夹具');
const fx = JSON.parse(fs.readFileSync(path.join(ROOT, 'internal/fixtures/reports-37.json'), 'utf8'));
ok(fx.records.length === REPLAY_FIXTURE.totalRecords, `records.length = ${fx.records.length} = 37`);
const keys = new Set(fx.records.map((r) => `${r.fp}|${r.entry}|${r.line}`));
ok(keys.size === REPLAY_FIXTURE.uniqueTriples, `唯一三元组 ${keys.size} = 16`);
ok(fx.records.length - keys.size === REPLAY_FIXTURE.duplicateDeliveries, `重复投递 ${fx.records.length - keys.size} = 21`);

if (failures.length) {
  console.error('\nFAIL:');
  for (const f of failures) console.error(`  ✗ ${f}`);
  process.exit(1);
}
console.log('\ncheck-generated-lines: ALL CHECKS PASSED');
