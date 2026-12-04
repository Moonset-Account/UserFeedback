// scripts/run-tests-v16-shim.mjs
//
// 在没有 Node >=18（node:test 内置测试运行器）的环境里，通过
// node-test-shim-loader.mjs 把 node:test 重定向到本地最小 shim，
// 加载并执行 tests/builder.test.mjs 的全部用例。
// 断言仍使用 node:assert/strict，与正式测试完全一致。
//
// 正式验收命令不变：node --test tests/*.test.mjs（Node 24.15.0）

import { runAll } from './node-test-shim.mjs';

await import('../tests/builder.test.mjs');
const failed = await runAll();
process.exit(failed === 0 ? 0 : 1);
