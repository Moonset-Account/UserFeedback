/**
 * server.test.mjs — 验证 scripts/serve.mjs 提供可用的本地 HTTP 静态入口。
 * 运行：npm test
 * 仅绑定 127.0.0.1 随机端口，请求合成页面资源，不访问任何外部目标。
 */

import { test, describe, before, after } from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import net from 'node:net';
import { spawn } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createStaticServer } from '../scripts/serve.mjs';

const WORKSPACE_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const SERVE_SCRIPT = path.join(WORKSPACE_ROOT, 'scripts', 'serve.mjs');

function getFreePort() {
  return new Promise((resolve, reject) => {
    const probe = net.createServer();
    probe.listen(0, '127.0.0.1', () => {
      const port = probe.address().port;
      probe.close(() => resolve(port));
    });
    probe.on('error', reject);
  });
}

/** 发送原始请求行（不经过 URL/fetch 的点段归一化），用于真正验证穿越防护。 */
function rawGet(port, rawPath) {
  return new Promise((resolve, reject) => {
    const req = http.request(
      { host: '127.0.0.1', port, path: rawPath, method: 'GET' },
      (res) => {
        let body = '';
        res.on('data', (chunk) => {
          body += chunk;
        });
        res.on('end', () => resolve({ status: res.statusCode, body }));
      },
    );
    req.on('error', reject);
    req.end();
  });
}

async function waitForHttp(url, { timeoutMs = 8000, intervalMs = 150 } = {}) {
  const deadline = Date.now() + timeoutMs;
  let lastError = null;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url);
      if (res.ok) return res;
      lastError = new Error(`status ${res.status}`);
    } catch (error) {
      lastError = error;
    }
    await new Promise((resolve) => setTimeout(resolve, intervalMs));
  }
  throw lastError ?? new Error('server did not become ready');
}

describe('本地静态服务器', () => {
  let server;
  let base;

  before(async () => {
    server = createStaticServer();
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
    const address = server.address();
    base = `http://127.0.0.1:${address.port}`;
  });

  after(async () => {
    await new Promise((resolve) => server.close(resolve));
  });

  test('GET / 返回 index.html 且引用入口模块与样式', async () => {
    const res = await fetch(`${base}/`);
    assert.equal(res.status, 200);
    assert.match(res.headers.get('content-type'), /text\/html/);
    const html = await res.text();
    assert.match(html, /<div id="app">/);
    assert.match(html, /\.\/src\/app\.js/);
    assert.match(html, /\.\/styles\.css/);
  });

  test('核心模块以正确 MIME 提供（浏览器 ESM 可加载）', async () => {
    const res = await fetch(`${base}/src/drag-core.js`);
    assert.equal(res.status, 200);
    assert.match(res.headers.get('content-type'), /text\/javascript/);
    const body = await res.text();
    assert.match(body, /export class CoalescedDragTracker/);
    assert.match(body, /export class NaiveDragTracker/);
  });

  test('浏览器测试页与其脚本可访问', async () => {
    const page = await fetch(`${base}/browser/browser-tests.html`);
    assert.equal(page.status, 200);
    const script = await fetch(`${base}/browser/browser-tests.js`);
    assert.equal(script.status, 200);
    assert.match(script.headers.get('content-type'), /text\/javascript/);
  });

  test('路径穿越被拒绝（原始 /../ 请求行），不存在的资源返回 404', async () => {
    const port = Number(new URL(base).port);
    const traversal = await rawGet(port, '/../package.json');
    assert.equal(traversal.status, 403, `穿越请求应被拒绝，实际 ${traversal.status}`);
    assert.ok(!traversal.body.includes('"name"'), '穿越响应不得包含工作区文件内容');

    // 对照：fetch 会把 /../ 归一化为根内的 /package.json，这是合法资源。
    const legit = await fetch(`${base}/package.json`);
    assert.equal(legit.status, 200);

    const missing = await fetch(`${base}/no-such-file.html`);
    assert.equal(missing.status, 404);
  });
});

describe('CLI 入口 scripts/serve.mjs（即 npm start）', () => {
  test('以子进程启动后在指定端口提供 index.html，关闭后退出', async () => {
    const port = await getFreePort();
    const child = spawn(process.execPath, [SERVE_SCRIPT], {
      cwd: WORKSPACE_ROOT,
      env: { ...process.env, HOST: '127.0.0.1', PORT: String(port) },
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    let stdout = '';
    let stderr = '';
    child.stdout.on('data', (chunk) => {
      stdout += chunk.toString();
    });
    child.stderr.on('data', (chunk) => {
      stderr += chunk.toString();
    });

    try {
      const res = await waitForHttp(`http://127.0.0.1:${port}/`);
      assert.match(res.headers.get('content-type'), /text\/html/);
      const html = await res.text();
      assert.match(html, /<div id="app">/);
      assert.match(stdout, /本地静态服务已启动/);

      const asset = await fetch(`http://127.0.0.1:${port}/src/drag-core.js`);
      assert.equal(asset.status, 200);
    } finally {
      child.kill('SIGTERM');
      await new Promise((resolve) => {
        const timer = setTimeout(() => {
          child.kill('SIGKILL');
          resolve();
        }, 3000);
        child.once('exit', () => {
          clearTimeout(timer);
          resolve();
        });
      });
    }

    if (child.exitCode !== 0 && child.signalCode !== 'SIGTERM') {
      assert.fail(`serve.mjs 异常退出 code=${child.exitCode} signal=${child.signalCode} stderr=${stderr}`);
    }
  });
});
