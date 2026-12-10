#!/usr/bin/env node
/**
 * 命令行核验入口（无需浏览器、无需联网、无第三方依赖）：
 *   node scripts/verify.mjs
 * 或  npm run verify
 *
 * 做三件事：
 *   1. 按公开样例逐字段核验“接收者持有7 → 主窗合并到9 → 只改0/1/2 → 旧8迟到”；
 *   2. 运行 tests/suite.js 的全部正常与边界检查；
 *   3. 把结构化结果写入 reports/verify-report.json，并以退出码反映是否全绿。
 */
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { runChecks } from '../tests/suite.js';
import {
  ROUND_BUDGET_BYTES,
  runCanonicalScenario,
  frameByteLength,
  createV9CatchupFrame,
  createV8Frame,
  createCatchupRequest,
  measureCanonicalThroughput,
} from '../js/core.js';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');

const line = (s = '') => console.log(s);
const okMark = (b) => (b ? 'PASS' : 'FAIL');

line('================================================================');
line(' 校屏副页版本汇合 · 题面样例核验 (fsync/1, 合成输入, localhost)');
line('================================================================');

const sample = runCanonicalScenario({ n: 37 });

line('');
line('【公开输入样例】接收者持有 7，主窗合并到 9，最终只改 0、1、2 号；旧 8 迟到。');
line('【公开可观察结果】最终显示 9 且 3 处取新值，副页追赶报文 ≤ 120 字节。');
line('');
line('报文台账（UTF-8 JSON 正文，按 TextEncoder 字节计费）：');
for (const rec of sample.meter.records) {
  const body = rec.v !== null && rec.phase === 'request'
    ? JSON.stringify(sample.frames.request)
    : rec.phase === 'catchup-delta'
      ? JSON.stringify(sample.frames.v9)
      : JSON.stringify(sample.frames.v8);
  line(`  #${String(rec.seq).padStart(2, '0')} [${rec.phase.padEnd(15)}] ${String(rec.bytes).padStart(3)} B  ${body}`);
  line(`       └ ${rec.label}`);
}
line('');
line(`  v9 追赶净差单帧字节      : ${frameByteLength(createV9CatchupFrame())} B（上限 ${ROUND_BUDGET_BYTES}）`);
line(`  追赶轮累计(请求+净差)    : ${sample.catchupBytes} B  -> ${okMark(sample.budget.ok)}（余量 ${sample.budget.remaining} B）`);
line(`  本轮全部链路正文合计     : ${sample.totalBytes} B（含迟到旧 v8 ${frameByteLength(createV8Frame())} B）`);
line('');
line('样例不变量：');
line(`  副页最终版本             : ${sample.highV}  -> ${okMark(sample.highV === 9)}（期望 9）`);
line(`  v9 应用结果              : ${sample.resultV9.outcome} -> ${okMark(sample.resultV9.outcome === 'applied')}`);
line(`  迟到 v8 结果             : ${sample.resultV8Late.outcome} -> ${okMark(sample.resultV8Late.outcome === 'stale')}`);
line(`  最终差异序号             : [${sample.diffIds.join(', ')}] -> ${okMark(JSON.stringify(sample.diffIds) === '[0,1,2]')}（期望 [0,1,2]）`);
line(`  两屏 37 枚序号/文字一致  : ${sample.finalMatch} -> ${okMark(sample.finalMatch === true)}`);
line(`  0/1/2 新值               : ${[0, 1, 2].map((i) => sample.receiver.get(i).text).join(' / ')}`);

const samplePass = sample.highV === 9
  && sample.resultV9.outcome === 'applied'
  && sample.resultV8Late.outcome === 'stale'
  && JSON.stringify(sample.diffIds) === '[0,1,2]'
  && sample.finalMatch
  && sample.budget.ok;

line('');
line('----------------------------------------------------------------');
line(' 正常 + 边界 + 性能 检查套件（与浏览器 tests/browser.html 同一份）');
line('----------------------------------------------------------------');

const report = runChecks();
for (const r of report.results) {
  const mark = r.ok ? '✓' : '✗';
  line(` ${mark} ${String(r.index + 1).padStart(2, '0')}. ${r.name}  (${r.ms}ms)`);
  line(`      ${r.detail}`);
  if (!r.ok && r.stack) line(`      ${r.stack.replace(/\n/g, '\n      ')}`);
}

const perf = measureCanonicalThroughput(500);
line('');
line('----------------------------------------------------------------');
line(` 性能小测：${perf.rounds} 轮样例重放 ${perf.totalMs}ms，平均 ${perf.avgMs}ms/轮，约 ${perf.roundsPerSecond} 轮/秒，一致 ${perf.matchedRounds}/${perf.rounds}`);
line('----------------------------------------------------------------');
line(` 套件结果：${report.passed}/${report.total} 通过，耗时 ${report.durationMs}ms`);
line(` 样例总判定：${samplePass ? 'PASS' : 'FAIL'}`);
line(` 全部判定  ：${report.ok && samplePass ? 'PASS' : 'FAIL'}`);

const reportDir = join(root, 'reports');
mkdirSync(reportDir, { recursive: true });
const payload = {
  generatedAt: new Date().toISOString(),
  sample: {
    pass: samplePass,
    highV: sample.highV,
    diffIds: sample.diffIds,
    finalMatch: sample.finalMatch,
    catchupBytes: sample.catchupBytes,
    catchupBudget: ROUND_BUDGET_BYTES,
    totalWireBytes: sample.totalBytes,
    v9FrameBytes: frameByteLength(createV9CatchupFrame()),
    v8FrameBytes: frameByteLength(createV8Frame()),
    requestBytes: frameByteLength(createCatchupRequest()),
    meterRecords: sample.meter.records,
  },
  suite: report,
  performance: perf,
};
const reportPath = join(reportDir, 'verify-report.json');
writeFileSync(reportPath, `${JSON.stringify(payload, null, 2)}\n`, 'utf8');
line(` 结构化报告已写入：${reportPath}`);

process.exit(report.ok && samplePass ? 0 : 1);
