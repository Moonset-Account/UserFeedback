#!/usr/bin/env node
// 生成两套精确体积的格式阅读包与全部合成稿件 .ms 样例。
// 幂等：可反复运行；浏览器与测试都以这里的产物为固定字节基线。

import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  DOCS,
  EDGE_DOCS,
  PACKAGE_BYTES,
  MIXED_BUDGET_BYTES,
  buildPackage,
  encodeManuscript,
  parsePackage,
} from '../src/shared/protocol.js';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const packagesDir = join(root, 'packages');
const fixturesDir = join(root, 'fixtures');
mkdirSync(packagesDir, { recursive: true });
mkdirSync(fixturesDir, { recursive: true });

console.log('== 生成格式阅读包 ==');
for (const kind of ['A', 'B']) {
  const bytes = buildPackage(kind, PACKAGE_BYTES[kind]);
  const file = join(packagesDir, `reader-${kind.toLowerCase()}.pkg`);
  writeFileSync(file, bytes);
  const reparsed = parsePackage(bytes, kind);
  if (bytes.length !== PACKAGE_BYTES[kind]) throw new Error(`${kind} 包体积错误`);
  if (reparsed.manifest.format !== kind) throw new Error(`${kind} 包清单回读错误`);
  console.log(`  packages/reader-${kind.toLowerCase()}.pkg  ${bytes.length} B  (约定 ${PACKAGE_BYTES[kind]} B, 回读 OK, framing=${reparsed.manifest.framing})`);
}

if (PACKAGE_BYTES.A !== 7168) throw new Error('A 包必须为 7168 字节（7 KiB）');
if (PACKAGE_BYTES.A + PACKAGE_BYTES.B !== MIXED_BUDGET_BYTES) {
  throw new Error(`A+B 必须恰好等于混读预算 ${MIXED_BUDGET_BYTES}`);
}
console.log(`  混读累计预算边界：${PACKAGE_BYTES.A} + ${PACKAGE_BYTES.B} = ${MIXED_BUDGET_BYTES} B（16 KiB，<= 预算）`);

console.log('== 生成合成稿件样例 ==');
for (const doc of [...DOCS, ...EDGE_DOCS]) {
  const bytes = encodeManuscript(doc);
  const file = join(fixturesDir, `${doc.id}.ms`);
  writeFileSync(file, bytes);
  const head = Array.from(bytes.subarray(0, 3)).map((b) => b.toString(16).padStart(2, '0')).join(' ');
  console.log(`  fixtures/${doc.id}.ms  ${String(bytes.length).padStart(5)} B  前缀 ${head}  行 ${doc.lines.length}`);
}

console.log('build 完成。');
