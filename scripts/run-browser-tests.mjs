#!/usr/bin/env node
// scripts/run-browser-tests.mjs — 浏览器测试 CLI 入口。
// 用法：node scripts/run-browser-tests.mjs
// 也可通过 npm run test:browser（package.json 已配置）。
import { runBrowserTests, formatReport } from './browser-runner.mjs';

try {
  const run = await runBrowserTests();
  console.log(formatReport(run));
  if (!run.ok) {
    console.error('\n浏览器测试未全部通过。');
    process.exitCode = 1;
  } else {
    console.log('\n浏览器测试全部通过。');
  }
} catch (err) {
  console.error('浏览器运行器执行失败：', err && err.stack ? err.stack : err);
  process.exitCode = 2;
}
