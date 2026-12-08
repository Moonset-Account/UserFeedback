// test/run-tests.mjs — 零依赖测试入口（Node >=16，无需 npm install）。
// 用法：node test/run-tests.mjs   或   npm test
import { runChecks } from './checks.js';

const report = await runChecks();

for (const r of report.results) {
  if (r.ok) {
    console.log(`PASS  ${r.name}${r.detail ? `  — ${r.detail}` : ''}`);
  } else {
    console.log(`FAIL  ${r.name}`);
    console.log(`      ${String(r.error).split('\n').join('\n      ')}`);
  }
}

console.log('\n────────────────────────────────────────────');
console.log(`总计 ${report.total} 项：通过 ${report.passed}，失败 ${report.failed}`);
if (report.failed > 0) {
  console.log('结果：FAILED');
  process.exitCode = 1;
} else {
  console.log('结果：ALL PASS');
}
