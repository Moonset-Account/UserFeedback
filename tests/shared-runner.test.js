// 验证文档中的两条 Node 命令路径（在本测试进程内以子进程执行，等价于用户在终端运行）：
//   1) npm test → node --expose-gc --test tests/node.test.js
//   2) npm run suites → node --expose-gc tests/run-suites.mjs
// 第 2 条进程内 D3 的 WeakRef 回收断言走真实强制 GC 分支。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { promisify } from 'node:util';

const execFileP = promisify(execFile);
const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const node = process.execPath;

// 本文件自身运行在 node --test 下；子进程若继承 NODE_TEST_CONTEXT 会被判定为递归测试而跳过文件。
const cleanEnv = { ...process.env };
for (const key of Object.keys(cleanEnv)) {
  if (key.startsWith('NODE_TEST_')) delete cleanEnv[key];
}
const run = (args) => execFileP(node, args, { cwd: root, timeout: 60000, env: cleanEnv });

test('npm test 等价命令：node --expose-gc --test tests/node.test.js 全部通过', async () => {
  const { stdout, stderr } = await run(['--expose-gc', '--test', join(root, 'tests', 'node.test.js')]);
  const combined = `${stdout}\n${stderr}`;
  assert.match(combined, /# tests 23|tests 23|pass 23|✔.*23|23\/23/, '应报告 23 个测试');
  assert.doesNotMatch(combined, /fail [1-9]|✖ failing/, '不应有失败');
});

test('npm run suites 等价命令：共享 runner 23/23，D3 以 gc=on 完成回收', async () => {
  const { stdout, stderr } = await run(['--expose-gc', join(root, 'tests', 'run-suites.mjs')]);
  console.log(stdout);
  if (stderr) console.error(stderr);
  assert.match(stdout, /结果：23\/23 通过，0 失败/, '共享 runner 应报告 23/23');
  assert.match(stdout, /WeakRef.*gc=on/, 'D3 应以 gc=on 运行');
});
