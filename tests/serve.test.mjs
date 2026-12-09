/*
 * serve.test.mjs —— 验证 tools/serve.mjs 能真正以 HTTP 提供页面（仅 localhost）
 *
 * 用随机端口启动服务进程，逐个请求关键文件并检查状态码与 content-type。
 */

import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

function startServe() {
  return new Promise((resolve, reject) => {
    const child = spawn('node', [path.join(ROOT, 'tools/serve.mjs'), '0'], {
      cwd: ROOT,
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    let out = '';
    const timer = setTimeout(() => {
      child.kill('SIGKILL');
      reject(new Error(`服务启动超时：${out}`));
    }, 5000);
    child.stdout.on('data', (chunk) => {
      out += chunk;
      const m = /服务已启动：http:\/\/127\.0\.0\.1:(\d+)/.exec(out);
      if (m) {
        clearTimeout(timer);
        resolve({ child, port: Number(m[1]) });
      }
    });
    child.on('error', reject);
  });
}

test('serve.mjs 提供主校样页、副页与校验页', async () => {
  const { child, port } = await startServe();
  try {
    const base = `http://127.0.0.1:${port}`;
    for (const [pathname, type] of [
      ['/index.html', 'text/html'],
      ['/side.html', 'text/html'],
      ['/tests/browser-check.html', 'text/html'],
      ['/assets/core.mjs', 'text/javascript'],
      ['/assets/style.css', 'text/css'],
    ]) {
      const res = await fetch(base + pathname);
      assert.equal(res.status, 200, `${pathname} 应返回 200`);
      assert.match(res.headers.get('content-type') || '', new RegExp(type), `${pathname} 的 content-type`);
    }
    const root = await fetch(base + '/');
    assert.equal(root.status, 200, '/ 应重定向到 index.html 内容（200）');
    assert.match(await root.text(), /主校样页/, '/ 应返回主校样页');

    const missing = await fetch(base + '/nope.html');
    assert.equal(missing.status, 404, '不存在的路径返回 404');

    // fetch 会自动规范化 “/../README.md”，这里用编码过的路径验证服务端拒绝越界访问。
    const outside = await fetch(base + '/..%2F..%2F..%2FREADME.md');
    assert.equal(outside.status, 403, '越出服务根目录的路径应被拒绝（403）');
  } finally {
    child.kill('SIGKILL');
  }
});
