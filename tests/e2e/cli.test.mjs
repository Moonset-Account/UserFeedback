// CLI 契约测试：以子进程方式运行 scripts/verify.sh 所调用的独立 E2E 入口，
// 验证其主入口判断、汇总输出与退出码（会再启动一次真实 Chrome，约 15–30 秒）。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(here, '../..');
const runner = resolve(here, 'run-e2e.mjs');

test('独立 E2E CLI 退出码为 0，并输出 12/12 通过汇总', { timeout: 180000 }, () => {
  const result = spawnSync(process.execPath, [runner], {
    cwd: workspaceRoot,
    encoding: 'utf8',
    timeout: 170000,
    env: { ...process.env, SCALE_E2E_DELAY_MS: process.env.SCALE_E2E_DELAY_MS || '300' },
  });

  assert.equal(
    result.status,
    0,
    `CLI 应以 0 退出。\n--- stdout ---\n${result.stdout}\n--- stderr ---\n${result.stderr}`,
  );
  assert.match(result.stdout, /结果：12\/12 项通过/);
  assert.match(result.stdout, /全部浏览器核验通过/);
  assert.match(result.stdout, /旧反例按钮被慢脚本阻塞到启用/);
});
