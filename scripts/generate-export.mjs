// generate-export.mjs — 用与浏览器完全相同的核心模块生成留档导出产物与核验报告
// 输出：
//   dist/public-print.html   实际外发的公开打印 HTML 字节（与页面“导出”按钮同一份构建）
//   dist/outbound-report.json 打印前/后两次字节扫描结果 + 打印流程模拟
//   dist/fixture-report.json  夹具结构化信息（供 tests/verify-bytes.py 跨语言比对）
// 运行：node scripts/generate-export.mjs

import { mkdirSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

import {
  DOCUMENT_MODEL,
  ANNOTATIONS,
  BODY_PARAGRAPHS,
  BODY_SIGNATURES,
  INTERNAL_SUPPLEMENT,
} from '../js/data.js';
import { scanOutboundBytes } from '../js/markers.js';
import {
  buildPublicPrintHtml,
  runPrintByteChecks,
  renderInlineRuns,
  paragraphPlainText,
} from '../js/export-core.js';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const DIST = path.join(ROOT, 'dist');
mkdirSync(DIST, { recursive: true });

const html = buildPublicPrintHtml(DOCUMENT_MODEL); // 内部已 fail-closed 扫描
const bytes = Buffer.from(html, 'utf8');
writeFileSync(path.join(DIST, 'public-print.html'), bytes);

// 模拟题面要求的“打印前后检查”：Node 环境没有真实打印对话框，注入确定性桩；
// 浏览器中 app.js 注入的是隐藏 iframe 的 contentWindow.print()。
const printCycle = runPrintByteChecks(html, {
  printTrigger: () => ({ simulated: true, channel: 'node-generator-stub' }),
});

const outboundReport = {
  generatedAt: new Date().toISOString(),
  artifact: 'dist/public-print.html',
  encoding: 'utf-8',
  byteLength: bytes.length,
  printCyclePass: printCycle.pass,
  beforePrint: printCycle.before,
  afterPrint: printCycle.after,
  printOutcome: printCycle.printOutcome,
  printError: printCycle.printError,
};
writeFileSync(path.join(DIST, 'outbound-report.json'), JSON.stringify(outboundReport, null, 2), 'utf8');

const approved = ANNOTATIONS.filter((g) => g.status === 'approved');
const internal = ANNOTATIONS.filter((g) => g.status === 'internal');

const fixtureReport = {
  totalGroups: ANNOTATIONS.length,
  approvedCount: approved.length,
  internalCount: internal.length,
  approvedIds: approved.map((g) => g.id),
  internalIds: internal.map((g) => g.id),
  bodyParagraphs: BODY_PARAGRAPHS.map((p) => ({
    id: p.id,
    plainText: paragraphPlainText(p),
    expectedInlineHtml: renderInlineRuns(p.runs),
    strongCount: p.runs.filter((r) => r.t === 'strong').length,
    emCount: p.runs.filter((r) => r.t === 'em').length,
  })),
  bodySignatureLines: BODY_SIGNATURES.map((s) => s.line),
  approvedSignatures: approved.map((g) => ({
    id: g.id,
    signature: g.signature,
    authorRole: g.authorRole,
    signedAt: g.signedAt,
    anchor: g.anchor,
    body: g.body,
  })),
  sourceMarkerCounts: {
    annotationMarkers: internal.length,
    supplementMarkers: INTERNAL_SUPPLEMENT.markers.length,
    shellTemplateMarkers: 1,
    shellCommentMarkers: 1,
    totalSourceMarkers: internal.length + INTERNAL_SUPPLEMENT.markers.length + 2,
  },
  exportMarkerCount: scanOutboundBytes(html).markerCount,
  exportLabelCount: scanOutboundBytes(html).labelCount,
};
writeFileSync(path.join(DIST, 'fixture-report.json'), JSON.stringify(fixtureReport, null, 2), 'utf8');

console.log(`已生成 ${path.relative(ROOT, path.join(DIST, 'public-print.html'))}（${bytes.length} 字节）`);
console.log(`批注组：${fixtureReport.totalGroups}（已批准 ${approved.length} / 内部 ${internal.length}）`);
console.log(`源侧私密标记基数：${fixtureReport.sourceMarkerCounts.totalSourceMarkers}；导出字节标记数：${fixtureReport.exportMarkerCount}，词面次数：${fixtureReport.exportLabelCount}`);
console.log(`打印前后核验 pass=${printCycle.pass}（before labels=${printCycle.before.labelCount}, after labels=${printCycle.after.labelCount}）`);

if (!printCycle.pass) {
  console.error('生成的导出未通过打印前后字节核验');
  process.exit(1);
}
