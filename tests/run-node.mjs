#!/usr/bin/env node
/* Node 测试入口：node tests/run-node.mjs
 * 执行 tests/cases.js 中与浏览器测试页完全相同的用例集，零依赖。 */
import { cases } from './cases.js';

const started = process.hrtime.bigint();
let passed = 0;
const failures = [];

for (const [index, testCase] of cases.entries()) {
  try {
    testCase.fn();
    passed += 1;
    console.log(`  ✓ [${String(index + 1).padStart(2, '0')}/${cases.length}] ${testCase.name}`);
  } catch (error) {
    failures.push({ name: testCase.name, error });
    console.error(`  ✗ [${String(index + 1).padStart(2, '0')}/${cases.length}] ${testCase.name}`);
    console.error(`      ${error && error.message ? error.message : error}`);
    if (error && error.stack) {
      const stackLine = String(error.stack).split('\n').slice(1, 4).join('\n      ');
      console.error(`      ${stackLine}`);
    }
  }
}

const elapsedMs = Number(process.hrtime.bigint() - started) / 1e6;
console.log('');
console.log(`测试结果：${passed} 通过 / ${failures.length} 失败 / 共 ${cases.length} 项（${elapsedMs.toFixed(1)}ms）`);

if (failures.length > 0) {
  console.error('');
  console.error('失败用例：');
  for (const f of failures) console.error(`  - ${f.name}`);
  process.exitCode = 1;
} else {
  console.log('全部通过。浏览器端请打开 http://localhost:8000/tests.html 查看同一套用例的页面结果。');
}
