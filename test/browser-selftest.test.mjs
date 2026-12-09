import { test } from 'node:test';
import assert from 'node:assert/strict';
import { runBrowserSelfTests } from '../src/app/selftest.js';
import { readDataText } from './helpers.mjs';

// selftest.js 是浏览器页面与 Node 共用的纯逻辑模块；
// 在 Node 中用仓库里的真实 map 跑一遍，保证页面自检代码本身无解析/断言错误。
// Worker 堆栈项在 Node 下不可用，应记为 skipped 而不是 failed。
test('浏览器自检模块在 Node 同构环境下核心断言全部通过', async () => {
  const mapJson = JSON.parse(await readDataText('bundle.js.map'));
  const result = await runBrowserSelfTests({ mapJson, workerStacks: null });
  const failures = result.checks.filter((c) => !c.ok && !c.skipped);
  assert.equal(failures.length, 0, failures.map((f) => `${f.name} :: ${f.detail}`).join('\n'));
  assert.ok(result.skipped >= 1, '应至少跳过 Worker 真实堆栈一项');
  assert.ok(result.passed >= 6, `应通过多数检查，实际 ${result.passed}`);
});
