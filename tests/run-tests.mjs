// tests/run-tests.mjs —— Node 命令行测试入口：node tests/run-tests.mjs
import { createRunner } from './harness.js';
import { defineSuite, perfLines } from './suite.js';

const runner = createRunner();
defineSuite(runner);

const isTty = Boolean(process.stdout.isTTY);
const GREEN = isTty ? '\x1b[32m' : '';
const RED = isTty ? '\x1b[31m' : '';
const DIM = isTty ? '\x1b[2m' : '';
const RESET = isTty ? '\x1b[0m' : '';

console.log('================================================================');
console.log(' 草稿分段投递 · 本地预览端 —— 功能/边界/性能验收套件');
console.log(` Node ${process.version} · 零依赖 · 合成输入`);
console.log('================================================================\n');

const { results, pass, fail, total, durationMs } = await runner.run({
  onResult(result) {
    const mark = result.ok ? `${GREEN}PASS${RESET}` : `${RED}FAIL${RESET}`;
    const timing = `${DIM}${result.durationMs}ms${RESET}`;
    console.log(` ${mark}  ${result.name}  ${timing}`);
    if (!result.ok) {
      console.log(`${RED}${result.error.split('\n').slice(0, 6).map((l) => `       ${l}`).join('\n')}${RESET}`);
    }
  },
});

if (perfLines.length > 0) {
  console.log('\n--- 性能记录 ---');
  for (const line of perfLines) console.log(` ${line}`);
}

console.log('\n----------------------------------------------------------------');
console.log(` 结果：${GREEN}${pass}/${total} 通过${RESET}${fail > 0 ? `，${RED}${fail} 失败${RESET}` : ''}，总耗时 ${durationMs}ms`);
console.log('----------------------------------------------------------------');

if (fail > 0) {
  console.log(`\n${RED}存在失败用例：${results.filter((r) => !r.ok).map((r) => r.name).join('；')}${RESET}\n`);
  process.exit(1);
}
console.log('\nALL_TESTS_PASSED\n');
process.exit(0);
