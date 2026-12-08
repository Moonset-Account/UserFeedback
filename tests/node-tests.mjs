// Node 入口：零依赖运行与浏览器完全相同的核心测试套件。
// 运行：node tests/node-tests.mjs   （或 npm run test:node）

import { createHarness } from '../src/core/test-harness.js';
import { registerCoreTests } from './core-suite.js';

const harness = createHarness();
registerCoreTests(harness);

const result = await harness.run({
  onTest(record) {
    const mark = record.status === 'pass' ? 'PASS' : 'FAIL';
    const line = `[${mark}] ${record.name} (${record.durationMs}ms)`;
    if (record.status === 'pass') {
      console.log(line);
    } else {
      console.error(line);
      console.error(`       ${record.message.split('\n').join('\n       ')}`);
    }
  },
});

console.log('');
console.log('────────────────────────────────────────────────────────');
console.log(`核心测试：${result.pass}/${result.total} 通过，${result.fail} 失败`);
console.log('────────────────────────────────────────────────────────');

if (result.fail > 0) {
  process.exitCode = 1;
}
