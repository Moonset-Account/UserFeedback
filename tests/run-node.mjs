// Node 入口：node tests/run-node.mjs（无第三方依赖，使用 node:assert）
import assert from "node:assert/strict";
import { registerTests } from "./cases.js";

let passed = 0;
let failed = 0;
const failures = [];
let currentSuite = "";

const harness = {
  test(name, fn) {
    currentSuite = name;
    try {
      fn();
      passed++;
      console.log(`  ✓ ${name}`);
    } catch (err) {
      failed++;
      failures.push({ name, err });
      console.log(`  ✗ ${name}`);
      console.log(`      ${err.message.split("\n")[0]}`);
    }
  },
  equal(actual, expected, msg) {
    assert.equal(actual, expected, msg);
  },
  deepEqual(actual, expected, msg) {
    assert.deepEqual(actual, expected, msg);
  },
  ok(value, msg) {
    assert.ok(value, msg);
  },
  throws(fn, matcher, msg) {
    assert.throws(fn, matcher, msg);
  },
  doesNotThrow(fn, msg) {
    assert.doesNotThrow(fn, msg);
  },
  get performance() {
    return globalThis.performance;
  },
};

console.log("运行共享测试集（Node 环境）...\n");
registerTests(harness);

console.log(`\n结果：${passed} 通过，${failed} 失败`);
if (failed > 0) {
  console.log("\n失败详情：");
  for (const { name, err } of failures) {
    console.log(`- ${name}\n  ${err.stack ?? err}`);
  }
  process.exit(1);
}
void currentSuite;
