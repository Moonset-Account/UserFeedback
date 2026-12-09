#!/usr/bin/env node
// 总核验入口：先跑 Node 测试套件，再尝试真实浏览器冒烟（可选）。
// 用法：node scripts/verify.mjs [--skip-browser]
// 零依赖、不联网。

import { spawnSync } from 'node:child_process';
import { readdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const skipBrowser = process.argv.includes('--skip-browser');

const testFiles = readdirSync(join(ROOT, 'test'))
  .filter((name) => name.endsWith('.test.mjs'))
  .map((name) => join('test', name));

console.log(`[verify] 发现 ${testFiles.length} 个测试文件：${testFiles.join(', ')}`);
const testRun = spawnSync(process.execPath, ['--test', ...testFiles], {
  cwd: ROOT,
  stdio: 'inherit',
});
if (testRun.status !== 0) {
  console.error('[verify] Node 测试未通过，停止后续浏览器冒烟。');
  process.exit(testRun.status ?? 1);
}

if (!skipBrowser) {
  console.log('\n[verify] 尝试浏览器冒烟（需要本机安装 Chrome/Edge/Chromium）…');
  const smoke = spawnSync(process.execPath, [join('scripts', 'browser-smoke.mjs')], {
    cwd: ROOT,
    stdio: 'inherit',
  });
  if (smoke.status !== 0) {
    console.error('[verify] 浏览器冒烟未通过（若本机没有浏览器，可用 --skip-browser 仅跑测试）。');
    process.exit(smoke.status ?? 1);
  }
}

console.log('\n[verify] 全部核验通过。');
