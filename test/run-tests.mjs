/**
 * 一键核验：先跑加载器单元/边界测试，再跑真实 Chrome E2E。
 * 用法：node test/run-tests.mjs   （或 npm run verify / npm test）
 */
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..');

function run(label, args) {
  console.log(`\n===== ${label}：node ${args.join(' ')} =====`);
  const result = spawnSync(process.execPath, args, {
    cwd: root,
    stdio: 'inherit',
    env: process.env,
  });
  if (result.status !== 0) {
    console.error(`\n[run-tests] ${label} 失败（exit=${result.status}），终止后续核验。`);
    process.exit(result.status ?? 1);
  }
}

run('单元与边界测试（加载器 + 服务器冒烟）', ['--test', 'test/loader.test.mjs', 'test/server-smoke.test.mjs']);
run('真实浏览器端到端核验', ['test/e2e-browser.mjs']);

console.log('\n[run-tests] 全部核验通过。');
