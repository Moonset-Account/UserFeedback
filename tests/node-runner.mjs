// Node 运行器（零第三方依赖，兼容 Node >=16）：node tests/node-runner.mjs
import assert from 'node:assert/strict';
import { performance } from 'node:perf_hooks';
import { runSuite } from './suite.mjs';

let passCount = 0;
let failCount = 0;
const failures = [];

runSuite({
  test: (name, fn) => {
    try {
      fn();
      passCount += 1;
      console.log(`  ✓ ${name}`);
    } catch (error) {
      failCount += 1;
      failures.push({ name, error });
      console.log(`  ✗ ${name}`);
    }
  },
  assertEqual: (actual, expected, message) => assert.deepEqual(actual, expected, message),
  assertTrue: (value, message) => assert.equal(value, true, message),
  assertFalse: (value, message) => assert.equal(value, false, message),
  now: () => performance.now(),
  results: () => failures,
});

console.log('');
if (failCount > 0) {
  console.error(`Node 测试：${passCount} 通过 / ${failCount} 失败`);
  for (const { name, error } of failures) {
    console.error(`\n✗ ${name}\n  ${error && error.stack ? error.stack.split('\n').slice(0, 3).join('\n  ') : error}`);
  }
  process.exitCode = 1;
} else {
  console.log(`Node 测试：全部 ${passCount} 项通过`);
}
