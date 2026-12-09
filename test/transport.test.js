// Node 端入口：node --test test/
// 端口由 node-port.js 提供（浏览器测试则用真实 MessageChannel）。

import test from 'node:test';
import assert from 'node:assert/strict';

import { createDualPorts } from '../src/node-port.js';
import { runAll } from './transport-cases.mjs';

const makePorts = () => createDualPorts();

test('全部共享用例（正常 / 边界 / 重传去重 / 16KiB 流控 / 性能）', async () => {
  const failures = [];
  const summary = await runAll(
    makePorts,
    (status, name, message) => {
      if (status === 'pass') {
        console.log(`  ✓ ${name}`);
      } else {
        failures.push({ name, message });
        console.log(`  ✗ ${name}\n      ${message}`);
      }
    },
  );
  console.log(`\n结果: ${summary.passed}/${summary.total} 通过，${summary.failed} 失败`);
  assert.equal(summary.failed, 0, `失败用例: ${JSON.stringify(failures, null, 2)}`);
});
