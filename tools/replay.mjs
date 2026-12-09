#!/usr/bin/env node
/**
 * 32 组目录项回放 CLI：读取合成样例与预言机，输出逐行判定与三零汇总。
 * 退出码：三零全部为 0 且 32 行全部匹配 → 0，否则 1。
 */
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { verifyExport } from '../src/verify.js';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const bundle = JSON.parse(await readFile(join(root, 'data', 'sample-export.json'), 'utf8'));
const expectationsDoc = JSON.parse(await readFile(join(root, 'test', 'expectations.json'), 'utf8'));

const report = verifyExport(bundle, expectationsDoc.expectations);
const { rows, totals } = report;

const docName = (id) => ({
  'dh-handbook': '员工手册',
  'dh-hr': 'HR制度汇编',
  'dh-it': '信息安全规范',
})[id] ?? id;

console.log('════════════════════════════════════════════════════════════');
console.log(` 32 组目录项回放 · 样例 ${bundle.export.bundleId}`);
console.log('════════════════════════════════════════════════════════════');
console.log(` ${'No'.padEnd(3)} ${'目录文字'.padEnd(22)} ${'文档'.padEnd(10)} ${'判定'.padEnd(16)} 目标 / 修复地址`);
console.log('─'.repeat(96));

for (const r of rows) {
  const verdict = r.match ? '✓ 命中预期' : '✗ 偏离预期';
  const target = r.expected?.kind === 'cut'
    ? `纯文本(裁撤 ${r.expected.cutSectionId})`
    : `${r.resolvedTarget?.docId ?? '-'} / ${r.resolvedTarget?.blockId ?? '-'}`;
  const link = r.publicHref ?? (r.status === 'cut' ? '（无 href，仅文字）' : '（无链接）');
  const text = r.text.length > 20 ? `${r.text.slice(0, 19)}…` : r.text;
  const line = [
    String(r.no).padEnd(3),
    text.padEnd(22),
    docName(r.groupDocId).padEnd(10),
    `${r.status}/${r.matchedBy ?? '-'}`.padEnd(16),
    `${verdict} | ${target} | ${link}`,
  ].join(' ');
  console.log(line);
  if (!r.match) {
    console.log(`    └─ ${r.mismatchReason}`);
    for (const d of r.diagnostics) console.log(`       · ${d}`);
  }
}

console.log('─'.repeat(96));
console.log(` 目录项总数            : ${totals.entries}`);
console.log(` 保留可点击链接        : ${totals.linked}`);
console.log(` 裁撤后纯文字条目      : ${totals.cut}`);
console.log(` 错指 misdirected      : ${totals.misdirected}  ${totals.misdirected === 0 ? '✓ ZERO' : '✗ FAIL'}`);
console.log(` 失效可点击链接 broken : ${totals.brokenClickable}  ${totals.brokenClickable === 0 ? '✓ ZERO' : '✗ FAIL'}`);
console.log(` 内部地址残留 residue  : ${totals.internalAddressResidue}  ${totals.internalAddressResidue === 0 ? '✓ ZERO' : '✗ FAIL'}`);

if (report.linkCheck.broken.length) {
  console.log('\n失效链接明细：');
  for (const b of report.linkCheck.broken) console.log(`  #${b.no} ${b.href} — ${b.reason}`);
}
if (report.residue.findings.length) {
  console.log('\n残留明细：');
  for (const f of report.residue.findings) console.log(`  ${f.file} [${f.rule}] ${f.value ?? ''}`);
}

const allMatch = rows.every((r) => r.match);
const ok = allMatch && totals.misdirected === 0 && totals.brokenClickable === 0 && totals.internalAddressResidue === 0 && totals.entries === 32;
console.log('════════════════════════════════════════════════════════════');
console.log(ok ? 'REPLAY_OK: 32 组全部回到原业务目标，三项计数均为 0。' : 'REPLAY_FAIL: 存在未通过项。');
process.exit(ok ? 0 : 1);
