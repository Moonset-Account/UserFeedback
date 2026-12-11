// 真实 Chrome CDP 冒烟的 node:test 包装：以子进程运行 tools/browser-smoke.mjs，
// 这样在仅允许 `node --test` 的执行环境中也能完成浏览器端到端核验。
// 运行：node --test --test-timeout=240000 tests/browser-smoke.test.mjs
// 未安装 Chrome 时冒烟脚本以退出码 3 跳过，本测试同样视为跳过。

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { ROOT } from '../tools/serve.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const smokeScript = path.join(here, '..', 'tools', 'browser-smoke.mjs');

test('Chrome 端到端：浏览器自测套件 + index?race=1 竞态八项 + 真实下载', { timeout: 240_000 }, async () => {
  const result = await new Promise((resolve) => {
    const child = spawn(process.execPath, [smokeScript, '--port', '8136', '--cdp-port', '9346'], {
      cwd: ROOT,
      env: process.env,
      stdio: ['ignore', 'pipe', 'pipe']
    });
    let stdout = '';
    let stderr = '';
    child.stdout.on('data', (chunk) => { stdout += chunk; });
    child.stderr.on('data', (chunk) => { stderr += chunk; });
    child.on('exit', (code) => resolve({ code, stdout, stderr }));
    child.on('error', (error) => resolve({ code: -1, stdout, stderr: stderr + error.message }));
  });

  console.log('----- browser-smoke stdout -----');
  console.log(result.stdout);
  if (result.stderr.trim()) {
    console.log('----- browser-smoke stderr -----');
    console.log(result.stderr);
  }

  if (result.code === 3) {
    console.log('Chrome 不可用，跳过浏览器冒烟（Node 核心与 HTTP 合约测试已覆盖逻辑）');
    return;
  }
  assert.equal(result.code, 0, `browser-smoke 失败，退出码 ${result.code}\n${result.stderr}\n${result.stdout}`);
  assert.ok(result.stdout.includes('浏览器自测：27 通过 / 0 失败'), '浏览器自测套件应 27/27 通过');
  assert.ok(result.stdout.includes('竞态结果 allPass=true'), '竞态八项必须全部通过');
  assert.ok(result.stdout.includes('✓ 下载核验：文件名属于场次二'), '应完成真实下载核验');
  assert.ok(result.stdout.includes('默认冷启动到场次一就绪'), '默认入口应正常启动');
  assert.ok(result.stdout.includes('点击场次二后署名翻转'), '默认入口手动换场应正确');
  assert.ok(result.stdout.includes('播放器 10.0s 重叠渲染：2 行'), '重叠时刻播放器应同时渲染两条');
});
