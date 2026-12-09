#!/usr/bin/env node
/**
 * 构建公开副本到 dist/public/：
 *  - 由 src/anchor-repair.js 统一生成修复后的目录页与各文档页（链接全部为同导出相对锚点）；
 *  - 复制公开样式；
 *  - 写出只含安全字段的 replay-report.json（绝不包含原始内部地址）。
 * 构建过程不访问网络。
 */
import { readFile, writeFile, rm, mkdir, copyFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { repairExport } from '../src/anchor-repair.js';
import { verifyExport } from '../src/verify.js';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const dist = join(root, 'dist', 'public');

const bundle = JSON.parse(await readFile(join(root, 'data', 'sample-export.json'), 'utf8'));
const expectationsDoc = JSON.parse(await readFile(join(root, 'test', 'expectations.json'), 'utf8'));

const report = verifyExport(bundle, expectationsDoc.expectations);
const { repaired } = report;

// 干净重建，避免旧产物残留（例如已裁章节的历史文件）。
await rm(dist, { recursive: true, force: true });
await mkdir(join(dist, 'documents'), { recursive: true });
await mkdir(join(dist, 'assets'), { recursive: true });

for (const file of repaired.files) {
  const outPath = join(dist, file.path);
  await mkdir(dirname(outPath), { recursive: true });
  await writeFile(outPath, file.content, 'utf8');
  console.log(`  write ${file.path} (${file.content.length} bytes)`);
}

await copyFile(join(root, 'assets', 'public.css'), join(dist, 'assets', 'public.css'));
console.log('  write assets/public.css');

// 公开核验报告：只放计数与每条目安全结果，禁止携带 rawHref / 诊断中的原始片段之外的地址。
const publicReport = {
  bundleId: bundle.export.bundleId,
  generatedBy: 'tools/build-public.mjs',
  totals: report.totals,
  items: repaired.tocItems.map((item) => ({
    no: item.no,
    text: item.text,
    groupDocId: item.groupDocId,
    kind: item.kind,
    href: item.href,
    target: item.target ? { docId: item.target.docId, blockId: item.target.blockId, publicId: item.target.publicId } : null,
  })),
};
await writeFile(join(dist, 'replay-report.json'), `${JSON.stringify(publicReport, null, 2)}\n`, 'utf8');
console.log('  write replay-report.json');

console.log(`\nbuild complete → ${dist}`);
console.log(`totals: ${JSON.stringify(report.totals)}`);
if (report.totals.misdirected || report.totals.brokenClickable || report.totals.internalAddressResidue) {
  console.error('ERROR: 构建前回放核验未达到三零，拒绝发布公开副本。');
  process.exit(1);
}
