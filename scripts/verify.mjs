// scripts/verify.mjs — 本地核验总入口：
//   1) 运行与浏览器共用的全部断言（test/checks.js）；
//   2) 生成真实下载包产物到 .verify-out/（round32 / round45 A/B / 朴素对照）；
//   3) 执行题面硬门禁：round32 UTF-8 包 <= 6144 字节、零内部泄漏、关系全读回；
//   4) 输出人类可读报告；任一失败以非零码退出。
// 用法：node scripts/verify.mjs   或   npm run verify
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { runChecks } from '../test/checks.js';
import { buildRound32, buildRound45 } from '../src/dataset.js';
import { exportGraph } from '../src/export-core.js';
import { naiveExport } from '../src/naive.js';
import { utf8Bytes, BUDGET_ROUND32_BYTES } from '../src/protocol.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const OUT_DIR = path.resolve(__dirname, '..', '.verify-out');
fs.mkdirSync(OUT_DIR, { recursive: true });

const lines = [];
const log = (msg = '') => {
  console.log(msg);
  lines.push(msg);
};

log('================ FDC 本地核验报告 ================');
log(`时间(本地合成运行)：${new Date().toISOString()}`);
log('数据：全部为随题合成输入；仅访问 localhost，无网络安装/外部请求。');
log('');

const report = await runChecks();
for (const r of report.results) {
  log(`${r.ok ? 'PASS' : 'FAIL'}  ${r.name}${r.detail ? `  — ${r.detail}` : ''}`);
  if (!r.ok) log(`      ${String(r.error).split('\n').join('\n      ')}`);
}
log('');
log(`断言合计：${report.total}，通过 ${report.passed}，失败 ${report.failed}`);
log('');

// ---- 产物与题面数字对照 ----
const g32 = buildRound32();
const r32 = exportGraph(g32, { budgetLimit: BUDGET_ROUND32_BYTES });
const naive32 = naiveExport(g32);
const naiveBytes = utf8Bytes(naive32);

const g45A = buildRound45({ swapTwins: false });
const g45B = buildRound45({ swapTwins: true });
const r45A = exportGraph(g45A);
const r45B = exportGraph(g45B);

fs.writeFileSync(path.join(OUT_DIR, 'round32.fdc.txt'), r32.text, 'utf8');
fs.writeFileSync(path.join(OUT_DIR, 'round45-order-a.fdc.txt'), r45A.text, 'utf8');
fs.writeFileSync(path.join(OUT_DIR, 'round45-order-b.fdc.txt'), r45B.text, 'utf8');
fs.writeFileSync(path.join(OUT_DIR, 'round32-naive-verbose.json'), naive32, 'utf8');

const reportJson = {
  generatedAt: new Date().toISOString(),
  budgetRound32Bytes: BUDGET_ROUND32_BYTES,
  round32: {
    compactBytes: r32.bytes,
    budgetOk: r32.budget.ok,
    budgetHeadroom: BUDGET_ROUND32_BYTES - r32.bytes,
    stats: r32.stats,
    leakHits: r32.leaks,
    naiveVerboseBytes: naiveBytes,
    promptBaselineBytes: 22881,
  },
  round45: {
    orderABytes: r45A.bytes,
    orderBBytes: r45B.bytes,
    causeOrderA: g45A.causes.map((c) => c.id),
    causeOrderB: g45B.causes.map((c) => c.id),
    statsA: r45A.stats,
  },
  tests: { total: report.total, passed: report.passed, failed: report.failed },
};
fs.writeFileSync(path.join(OUT_DIR, 'report.json'), JSON.stringify(reportJson, null, 2), 'utf8');

log('---------------- 尺寸与门禁 ----------------');
log(`round32 紧凑 FDC1 包：${r32.bytes} B（上限 ${BUDGET_ROUND32_BYTES} B，余量 ${BUDGET_ROUND32_BYTES - r32.bytes} B）-> ${r32.budget.ok ? '达标 ✅' : '超标 ❌'}`);
log(`round32 关系读回：入口 ${r32.stats.entries} / 原因 ${r32.stats.causes} / 因果边 ${r32.stats.causeEdges} / 回指边 ${r32.stats.backEdges}`);
log(`round32 外泄扫描命中：${r32.leaks.length}（应为 0）`);
log(`round32 朴素 verbose JSON 对照包：${naiveBytes} B（题面基线数字 22881 B；结构同构的朴素全量导出）`);
log(`round45 紧凑包：A 序 ${r45A.bytes} B / B 序 ${r45B.bytes} B；原因行序 A=[${g45A.causes.map((c) => c.id).join(',')}] B=[${g45B.causes.map((c) => c.id).join(',')}]`);
log('');
log(`产物目录：${OUT_DIR}`);
log('  - round32.fdc.txt                 （32 入口验收下载包，可直接文本阅读）');
log('  - round45-order-a.fdc.txt / -b    （同名原因互换前后两份包）');
log('  - round32-naive-verbose.json      （本地对照用朴素包，含合成内部字段，不进入应用导出）');
log('  - report.json                      （机器可读核验结果）');

const gateFailures = [];
if (report.failed > 0) gateFailures.push('存在失败断言');
if (!r32.budget.ok) gateFailures.push('round32 超过 6144 字节');
if (r32.leaks.length !== 0) gateFailures.push('round32 包存在内部信息泄漏命中');
if (r32.stats.entries !== 32 || r32.stats.causeEdges !== 128 || r32.stats.backEdges !== 21) {
  gateFailures.push('round32 关系读回统计不符');
}
if (g45A.causes.map((c) => c.id).join(',') === g45B.causes.map((c) => c.id).join(',')) {
  gateFailures.push('round45 互换未改变原因行序');
}

log('');
if (gateFailures.length === 0) {
  log('================ 核验结论：全部通过 ✅ ================');
  fs.writeFileSync(path.join(OUT_DIR, 'VERDICT.txt'), 'PASS\n', 'utf8');
  process.exitCode = 0;
} else {
  log('================ 核验结论：失败 ❌ ================');
  gateFailures.forEach((f) => log(`- ${f}`));
  fs.writeFileSync(path.join(OUT_DIR, 'VERDICT.txt'), `FAIL\n${gateFailures.join('\n')}\n`, 'utf8');
  process.exitCode = 1;
}
