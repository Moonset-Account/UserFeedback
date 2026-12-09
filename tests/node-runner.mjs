// node-runner.mjs —— Node 端运行器：用纯 JS 模拟 DOM 跑同一套用例。
// 运行：node tests/node-runner.mjs（或 npm test）
import { runSuite, buildFakeTable } from './cases.js';

const env = {
  kind: 'node',
  buildTable: buildFakeTable,
  document: undefined,
  appHandle: undefined,
};

const report = await runSuite(env);
console.log(report.text);
console.log('');
console.log(`合计 ${report.total}：通过 ${report.passed}，失败 ${report.failed}，跳过 ${report.skipped}`);
process.exitCode = report.failed === 0 ? 0 : 1;
