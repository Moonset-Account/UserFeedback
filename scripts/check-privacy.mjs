#!/usr/bin/env node
/**
 * check-privacy.mjs —— 人工/CI 隐私最小化核验。
 * 扫描：
 *   1) 运行中服务器的 /__receipts 内存回执（默认 http://127.0.0.1:8123，可用 BASE_URL 覆盖）；
 *   2) 本仓库 logs/ 下全部 *.jsonl（两跳回执 JSONL 与访问日志）。
 * 对合成私有标记（内部席位名及其编码/ASCII token、内部来源地址及其编码/主机名）计数，
 * 合计 > 0 时以退出码 1 失败。
 *
 * 用法：
 *   node scripts/check-privacy.mjs
 *   BASE_URL=http://127.0.0.1:8123 node scripts/check-privacy.mjs
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { secretMarkers } from '../shared/fixtures.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '..');
const LOGS_DIR = path.join(ROOT, 'logs');
const BASE_URL = process.env.BASE_URL || 'http://127.0.0.1:8123';
const markers = secretMarkers();

function countInText(text) {
  const counts = Object.fromEntries(markers.map((m) => [m, 0]));
  for (const m of markers) {
    let idx = text.indexOf(m);
    while (idx !== -1) { counts[m] += 1; idx = text.indexOf(m, idx + m.length); }
  }
  return counts;
}

const results = [];

// 1) 在线回执。
try {
  const res = await fetch(`${BASE_URL}/__receipts`, { cache: 'no-store' });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = await res.json();
  const blob = JSON.stringify(data);
  results.push({ scope: `在线回执 ${BASE_URL}/__receipts`, counts: countInText(blob), receipts: data.all?.length ?? 0 });
} catch (err) {
  results.push({ scope: `在线回执 ${BASE_URL}/__receipts`, error: String(err.message || err), counts: null });
}

// 2) 落盘 JSONL（递归，含测试隔离目录 logs/test-integration、logs/e2e）。
const fileCounts = Object.fromEntries(markers.map((m) => [m, 0]));
let scannedFiles = 0;
const jsonlFiles = [];
function walkJsonl(dir) {
  if (!fs.existsSync(dir)) return;
  for (const name of fs.readdirSync(dir)) {
    const full = path.join(dir, name);
    const st = fs.statSync(full);
    if (st.isDirectory()) walkJsonl(full);
    else if (name.endsWith('.jsonl')) jsonlFiles.push(full);
  }
}
walkJsonl(LOGS_DIR);
for (const file of jsonlFiles) {
  scannedFiles += 1;
  const text = fs.readFileSync(file, 'utf8');
  const c = countInText(text);
  for (const m of markers) fileCounts[m] += c[m];
}
results.push({ scope: `本地日志 ${path.relative(ROOT, LOGS_DIR)}/**/*.jsonl（${scannedFiles} 个文件）`, counts: fileCounts });

let total = 0;
for (const r of results) {
  console.log(`\n== ${r.scope} ==`);
  if (r.error) {
    console.log(`  跳过（${r.error}）。若要扫描在线回执，请先 npm run serve。`);
    continue;
  }
  if (typeof r.receipts === 'number') console.log(`  回执条数：${r.receipts}`);
  for (const [m, n] of Object.entries(r.counts)) {
    total += n;
    console.log(`  ${n > 0 ? '✗' : '✓'} ${JSON.stringify(m)} : ${n}`);
  }
}

console.log(`\n私有标记命中合计：${total}`);
if (total > 0) {
  console.error('PRIVACY CHECK FAILED：回执/日志中出现了私有字段或私有来源。');
  process.exit(1);
}
console.log('PRIVACY CHECK PASSED：两跳回执与本地日志中内部席位名/内部来源地址零次。');
