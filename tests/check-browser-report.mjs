// =============================================================================
// tests/check-browser-report.mjs —— 解析无头 Chrome --dump-dom 输出中的测试结果 JSON
// 用法：node tests/check-browser-report.mjs .tmp/browser-dom.html
// 退出码：全部通过 0；有失败 1；结果缺失/损坏 3。
// =============================================================================

import { readFileSync } from 'node:fs';

const domPath = process.argv[2];
if (!domPath) {
  console.error('用法：node tests/check-browser-report.mjs <chrome-dump-dom.html>');
  process.exit(2);
}

let dom;
try {
  dom = readFileSync(domPath, 'utf8');
} catch (error) {
  console.error(`无法读取 DOM 转储文件：${error.message}`);
  process.exit(2);
}

const match = dom.match(/<script[^>]*id="test-results"[^>]*>([\s\S]*?)<\/script>/);
if (!match) {
  console.error('未找到 #test-results 结果节点：浏览器测试页可能尚未执行完成或 Chrome 启动失败。');
  console.error('--- DOM 末尾 800 字符 ---');
  console.error(dom.slice(-800));
  process.exit(3);
}

let summary;
try {
  summary = JSON.parse(match[1]);
} catch (error) {
  console.error(`#test-results JSON 解析失败：${error.message}`);
  console.error(match[1].slice(0, 500));
  process.exit(3);
}

for (const result of summary.results ?? []) {
  console.log(`${result.ok ? 'PASS' : 'FAIL'}  ${result.name}${result.detail ? ` —— ${result.detail}` : ''}`);
}

console.log('');
console.log(`浏览器核验：${summary.pass ?? '?'} 通过 / ${summary.fail ?? '?'} 失败（status=${summary.status}，共 ${summary.total ?? '?'} 项）`);
if (summary.metrics) console.log(`页面指标：${JSON.stringify(summary.metrics)}`);

if (summary.status === 'pass') process.exit(0);
process.exit(1);
