#!/usr/bin/env node
'use strict';

/*
 * 由合成输入 data/reports.json 经 js/core.js 生成对外独立 JSON：
 *   dist/hit-windows.json （无尾随换行，字节数即外发预算口径）
 * 生成后立即用同一核心做合规检查，不合规则以非零码退出。
 */

const fs = require('node:fs');
const path = require('node:path');
const Core = require(path.join(__dirname, '..', 'js', 'core.js'));

const root = path.join(__dirname, '..');
const rows = JSON.parse(fs.readFileSync(path.join(root, 'data', 'reports.json'), 'utf8'));

const aggregated = Core.aggregateReports(rows);
const json = Core.serializePublicJson(aggregated.totals);
const inspection = Core.inspectPublicJson(json);

const distDir = path.join(root, 'dist');
fs.mkdirSync(distDir, { recursive: true });
const outPath = path.join(distDir, 'hit-windows.json');
fs.writeFileSync(outPath, json, { encoding: 'utf8' });

console.log('written: ' + path.relative(root, outPath));
console.log('json   : ' + json);
console.log('bytes  : ' + inspection.bytes + ' / ' + Core.PUBLIC_JSON_MAX_BYTES + ' (UTF-8)');
console.log('schema : ' + (inspection.schemaOk ? 'ok' : 'invalid'));
console.log('forbidden hits: ' + (inspection.forbiddenHits.length === 0 ? 'none' : JSON.stringify(inspection.forbiddenHits)));

if (!inspection.ok) {
  console.error('public artifact failed compliance checks');
  process.exit(1);
}
console.log('build: OK');
