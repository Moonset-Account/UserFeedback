// Node 测试运行器（零依赖）：执行与浏览器完全相同的同构套件。
// 运行：node test/node-tests.js
import { suite } from './shared-suite.js';

let passed = 0;
let failed = 0;
const failures = [];

console.log(`# 同构测试套件（Node ${process.version}），共 ${suite.length} 项\n`);

for (const testCase of suite) {
  const start = process.hrtime.bigint();
  try {
    const detail = await testCase.run();
    const ms = (Number(process.hrtime.bigint() - start) / 1e6).toFixed(2);
    passed += 1;
    console.log(`ok ${passed + failed} - ${testCase.name} (${ms}ms)${detail ? ` :: ${JSON.stringify(detail)}` : ''}`);
  } catch (error) {
    failed += 1;
    failures.push({ name: testCase.name, error });
    console.log(`not ok ${passed + failed} - ${testCase.name}`);
    console.log(`  ${error.stack.split('\n').join('\n  ')}`);
  }
}

console.log(`\n# 通过 ${passed} / 失败 ${failed} / 合计 ${suite.length}`);
if (failed) {
  console.error(`\n失败用例：${failures.map((item) => item.name).join(' | ')}`);
  process.exit(1);
}
console.log('全部通过');
