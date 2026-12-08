// Node 本地测试入口（仅用 Node 内置能力，不联网、不安装依赖）。
// 用法：node tests/node-run.js

import { runSuite } from './cases.js';

const summary = await runSuite(console);
if (summary.failed > 0) {
  process.exitCode = 1;
}
