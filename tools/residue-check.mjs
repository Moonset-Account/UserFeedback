#!/usr/bin/env node
/**
 * 公开副本内部地址残留磁盘扫描：递归读取 dist/public 下的文本产物，
 * 使用 src/verify.js 的同一套规则（裁撤原始地址精确匹配 + 内部地址形态正则）。
 * 退出码：残留 0 → 0；否则 1。
 */
import { readFile, readdir, stat } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { dirname, join, relative } from 'node:path';
import { scanResidue } from '../src/verify.js';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const dist = join(root, 'dist', 'public');
const bundle = JSON.parse(await readFile(join(root, 'data', 'sample-export.json'), 'utf8'));

const TEXT_EXT = new Set(['.html', '.css', '.js', '.json', '.txt', '.svg', '.map']);

async function walk(dir) {
  const out = [];
  let entries;
  try {
    entries = await readdir(dir, { withFileTypes: true });
  } catch {
    return out;
  }
  for (const entry of entries) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) out.push(...await walk(full));
    else if (TEXT_EXT.has(entry.name.slice(entry.name.lastIndexOf('.')).toLowerCase())) {
      const s = await stat(full);
      if (s.size <= 2_000_000) out.push({ path: relative(dist, full), content: await readFile(full, 'utf8') });
    }
  }
  return out;
}

const files = await walk(dist);
if (!files.length) {
  console.error(`[residue] 未发现 ${dist} 下的产物，请先运行 npm run build。`);
  process.exit(2);
}

const result = scanResidue(files, bundle);
console.log(`[residue] 扫描 ${files.length} 个文本文件（dist/public）`);
for (const f of files) console.log(`  - ${f.path}`);
console.log(`[residue] 禁用精确地址（裁撤条目）: ${result.cutAddresses.length} 条`);
console.log(`[residue] 内部地址残留数 = ${result.count}`);
if (result.findings.length) {
  for (const f of result.findings) {
    console.log(`  ✗ ${f.file} [${f.rule}] no=${f.no ?? '-'} ${f.value ?? ''} (x${f.occurrences})`);
  }
  process.exit(1);
}
console.log('[residue] RESIDUE_OK: 公开副本中无裁撤地址、无绝对内部地址 / IP 端点 / 内部令牌残留。');
