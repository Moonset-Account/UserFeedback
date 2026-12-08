// tests/run-node.mjs
// Headless 核验：node tests/run-node.mjs
// DOM 用例在此环境自动跳过，其余用例与浏览器内执行的是同一份代码。
import sampleDoc from '../data/sample.js';
import { runAllCases } from './cases.js';

const { results } = await runAllCases(sampleDoc);

let pass = 0;
let fail = 0;
let skipped = 0;
for (const r of results) {
  if (r.status === 'pass') {
    pass += 1;
    console.log(`  PASS  ${r.name} (${r.ms}ms)`);
  } else if (r.status === 'skipped') {
    skipped += 1;
    console.log(`  SKIP  ${r.name} — ${r.detail}`);
  } else {
    fail += 1;
    console.log(`  FAIL  ${r.name}\n        ${r.detail.replace(/\n/g, '\n        ')}`);
  }
}
console.log(`\n合计: ${pass} 通过 / ${fail} 失败 / ${skipped} 跳过（浏览器专属）`);
process.exit(fail === 0 ? 0 : 1);
