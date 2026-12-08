#!/usr/bin/env node
/**
 * Node 核心验收测试（零依赖，Node >=16 直接运行：node tests/core.test.mjs）。
 * 执行与浏览器完全相同的 src/acceptance.js 检查集合，后端为光栅化 mock Canvas。
 * 退出码：全部通过 0，否则 1。
 */
import { writeFileSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { runAcceptanceChecks } from '../src/acceptance.js';
import { nodeBackend } from './helpers/mock-canvas.js';
import { MAX_DRAW_CALLS, VIEW_WIDTH } from '../src/waveform.js';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..');

console.log('=== 波形视图 Node 核心验收（mock Canvas2D 光栅 + 调用计数）===');
console.log(`VIEW_WIDTH=${VIEW_WIDTH}px  MAX_DRAW_CALLS=${MAX_DRAW_CALLS}\n`);

const report = runAcceptanceChecks(nodeBackend);

for (const r of report.results) {
  console.log(`${r.ok ? 'ok  ' : 'FAIL'} ${r.id}  ${r.name}`);
  if (r.detail) console.log(`      ${r.detail.replace(/\n/g, '\n      ')}`);
  if (!r.ok) console.log(`      ${r.detail}`);
}

console.log(`\n通过 ${report.passed}/${report.total}；失败 ${report.failed}`);

const outDir = join(root, '.verify');
mkdirSync(outDir, { recursive: true });
writeFileSync(join(outDir, 'node-core-report.json'), JSON.stringify(report, null, 2));
console.log(`报告已写入 .verify/node-core-report.json`);

process.exit(report.ok ? 0 : 1);
