/* Node 冒烟测试：node tests/node-runner.js（Node >= 18 自带 Web Crypto） */
import { memoryTests, runSuite } from './tests.js';

const results = await runSuite(memoryTests);
let failed = 0;
for (const r of results) {
  const tag = r.ok ? 'PASS' : 'FAIL';
  console.log(`${tag}  ${r.name} (${r.ms.toFixed(1)}ms)`);
  if (!r.ok) {
    failed += 1;
    console.log(`        └─ ${r.error}`);
  }
}
console.log(`\n${results.length - failed}/${results.length} 通过`);
process.exit(failed === 0 ? 0 : 1);
