// Headline end-to-end verification + artifact export.
// Run: node scripts/verify.mjs   (or `npm run verify`, which regenerates data)
//
// Exits non-zero if any invariant fails. Writes:
//   dist/merged-32.svg, dist/merged-45.svg, dist/merged-boundary.svg
//   dist/buggy-export-32.svg, dist/verification-report.json
import { writeFileSync, mkdirSync, readFileSync, existsSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createLegendSet, createBoundarySet, createBuggyExport } from '../src/core/synthetic-fixtures.js';
import { mergeLegendFragments } from '../src/core/legend-merge.js';
import { verifyExportAgainstFragments, auditPrivatePaintRemoval } from '../src/core/verify-export.js';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const dist = resolve(root, 'dist');
mkdirSync(dist, { recursive: true });

const results = [];
let failures = 0;

function check(name, condition, detail = '') {
  const ok = !!condition;
  if (!ok) failures += 1;
  results.push({ name, ok, detail: detail === '' ? null : detail });
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? `  — ${detail}` : ''}`);
}

function runDataset(dataset, { expectAllGreen = true, mode = 'merged' } = {}) {
  const merged = mergeLegendFragments(dataset.fragments, { name: `merged-${dataset.name}` });
  const verification = verifyExportAgainstFragments(merged.svg, dataset.fragments, { mode });
  const audit = auditPrivatePaintRemoval(merged.svg, merged);
  return { merged, verification, audit };
}

console.log('== 32 份图例 ==');
const set32 = createLegendSet(32);
const r32 = runDataset(set32);
check('32: 片段数', r32.merged.totals.fragmentCount === 32);
check('32: 有实际引用的图例数 = 32', r32.merged.totals.legendsWithResolvedReferences === 32, String(r32.merged.totals.legendsWithResolvedReferences));
check('32: 公开定义数 = 32（≤ 引用图例数）', r32.merged.totals.publicDefinitionCount === 32, String(r32.merged.totals.publicDefinitionCount));
check('32: 移除私有颜料 = 32', r32.merged.totals.removedPrivateDefinitionCount === 32, String(r32.merged.totals.removedPrivateDefinitionCount));
check('32: 全部 64 个引用落点颜色一致', r32.verification.totals.matchedReferenceChecks === 64 && r32.verification.totals.failedReferenceChecks === 0,
  `${r32.verification.totals.matchedReferenceChecks}/64`);
check('32: 串色图例数 = 0', r32.verification.totals.crossColorLegendCount === 0);
check('32: 无未解析本地引用', r32.verification.totals.unresolvedReferenceCount === 0);
check('32: 私有颜料审计无泄漏', r32.audit.ok && r32.audit.leakedCount === 0);
check('32: 下载文本不含 ink-private', !r32.merged.svg.includes('ink-private'));
writeFileSync(resolve(dist, 'merged-32.svg'), r32.merged.svg, 'utf8');

console.log('== 45 份图例 ==');
const set45 = createLegendSet(45);
const r45 = runDataset(set45);
check('45: 片段数', r45.merged.totals.fragmentCount === 45);
check('45: 有实际引用的图例数 = 45', r45.merged.totals.legendsWithResolvedReferences === 45);
check('45: 公开定义数 = 45（≤ 引用图例数）', r45.merged.totals.publicDefinitionCount === 45, String(r45.merged.totals.publicDefinitionCount));
check('45: 公开定义数 ≤ 有实际引用图例数', r45.merged.totals.publicDefinitionCount <= r45.merged.totals.legendsWithResolvedReferences);
check('45: 移除私有颜料 = 45', r45.merged.totals.removedPrivateDefinitionCount === 45);
check('45: 全部 90 个引用落点颜色一致', r45.verification.totals.matchedReferenceChecks === 90 && r45.verification.totals.failedReferenceChecks === 0,
  `${r45.verification.totals.matchedReferenceChecks}/90`);
check('45: 串色图例数 = 0', r45.verification.totals.crossColorLegendCount === 0);
check('45: 私有颜料审计无泄漏', r45.audit.ok && r45.audit.leakedCount === 0);
writeFileSync(resolve(dist, 'merged-45.svg'), r45.merged.svg, 'utf8');

console.log('== 题面故障样例（朴素合并 32）==');
const buggy32 = createBuggyExport(set32);
writeFileSync(resolve(dist, 'buggy-export-32.svg'), buggy32, 'utf8');
const buggyV = verifyExportAgainstFragments(buggy32, set32.fragments, { mode: 'legacy' });
check('故障样例: 含 64 个颜料定义（32 ink 重复 + 32 私有）', buggyV.totals.paintDefinitionCount === 64, String(buggyV.totals.paintDefinitionCount));
check('故障样例: 比实际需要多 32 个定义', buggyV.totals.paintDefinitionCount - 32 === 32);
check('故障样例: 31 个图例串色（仅第 1 份落点正确）', buggyV.totals.crossColorLegendCount === 31, String(buggyV.totals.crossColorLegendCount));
check('故障样例: 仅 2/64 引用落点颜色正确', buggyV.totals.matchedReferenceChecks === 2, String(buggyV.totals.matchedReferenceChecks));

console.log('== 边界条件集 ==');
const boundary = createBoundarySet();
const rb = runDataset(boundary);
check('边界: 8 个片段', rb.merged.totals.fragmentCount === 8);
check('边界: 5 个图例有可解析引用', rb.merged.totals.legendsWithResolvedReferences === 5, String(rb.merged.totals.legendsWithResolvedReferences));
check('边界: 5 个公开定义', rb.merged.totals.publicDefinitionCount === 5);
check('边界: 移除 4 个无引用颜料', rb.merged.totals.removedPrivateDefinitionCount === 4);
check('边界: 1 个悬空引用被报告', rb.merged.totals.brokenReferenceCount === 1);
check('边界: 已解析图例全部颜色一致', boundary.expected.resolvedLegendIndexes.every((i) => rb.verification.legends[i].allMatch));
check('边界: 悬空 #ink-missing 保持无落点', rb.verification.totals.unresolvedReferences.length === 1 && rb.verification.totals.unresolvedReferences[0].target === 'ink-missing');
check('边界: 私有颜料审计无泄漏', rb.audit.ok && rb.audit.leakedCount === 0);
writeFileSync(resolve(dist, 'merged-boundary.svg'), rb.merged.svg, 'utf8');

console.log('== 磁盘随题样例（若已生成）==');
const data32Path = resolve(root, 'data', 'legends-32.json');
if (existsSync(data32Path)) {
  const onDisk = JSON.parse(readFileSync(data32Path, 'utf8'));
  const rd = runDataset(onDisk);
  check('data/legends-32.json: 32 片段且核验通过', onDisk.fragments.length === 32 && rd.verification.ok);
} else {
  console.log('SKIP  data/legends-32.json 尚未生成（运行 npm run generate）');
}

const report = {
  generatedAt: new Date().toISOString(),
  node: process.version,
  summary: {
    checks: results.length,
    passed: results.filter((r) => r.ok).length,
    failed: failures,
  },
  datasets: {
    '32': {
      totals: r32.merged.totals,
      verification: r32.verification.totals,
      audit: { ok: r32.audit.ok, removedCount: r32.audit.removedCount, leakedCount: r32.audit.leakedCount },
      output: 'dist/merged-32.svg',
      bytes: Buffer.byteLength(r32.merged.svg),
    },
    '45': {
      totals: r45.merged.totals,
      verification: r45.verification.totals,
      audit: { ok: r45.audit.ok, removedCount: r45.audit.removedCount, leakedCount: r45.audit.leakedCount },
      output: 'dist/merged-45.svg',
      bytes: Buffer.byteLength(r45.merged.svg),
    },
    boundary: {
      totals: rb.merged.totals,
      verification: rb.verification.totals,
      audit: { ok: rb.audit.ok, removedCount: rb.audit.removedCount, leakedCount: rb.audit.leakedCount },
      output: 'dist/merged-boundary.svg',
      bytes: Buffer.byteLength(rb.merged.svg),
    },
    buggy32: {
      totals: buggyV.totals,
      output: 'dist/buggy-export-32.svg',
    },
  },
  checks: results,
};
writeFileSync(resolve(dist, 'verification-report.json'), `${JSON.stringify(report, null, 2)}\n`, 'utf8');

console.log(`\n核验完成：${report.summary.passed}/${report.summary.checks} 项通过，失败 ${failures} 项`);
console.log('产物目录 dist/ 与 dist/verification-report.json');
process.exit(failures === 0 ? 0 : 1);
