#!/usr/bin/env node
// Node 零依赖测试入口：node tests/run-node.js
// 退出码 0 = 全部通过；非 0 = 存在失败（可直接用于 CI / 核验脚本）。
import { runSuite, formatTextReport } from './suite.js';

const report = runSuite();
process.stdout.write(`${formatTextReport(report)}\n`);

if (!report.ok) {
  process.stdout.write('\n失败项明细：\n');
  for (const c of report.checks.filter((x) => !x.ok)) {
    process.stdout.write(`- ${c.name}\n  ${c.detail}\n`);
  }
}
process.exit(report.ok ? 0 : 1);
