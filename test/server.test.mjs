import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..');

function startServer() {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [join(root, 'server.mjs'), '--port', '0'], {
      cwd: root,
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    let buffer = '';
    const timer = setTimeout(() => {
      child.kill();
      reject(new Error('服务器未就绪'));
    }, 10_000);
    child.stdout.setEncoding('utf8');
    child.stdout.on('data', (chunk) => {
      buffer += chunk;
      const match = buffer.match(/ANNOTATION_LISTENING (\d+)/);
      if (match) {
        clearTimeout(timer);
        resolve({ child, base: `http://127.0.0.1:${match[1]}` });
      }
    });
    child.on('error', reject);
  });
}

let server;
test.before(async () => {
  server = await startServer();
});

test.after(() => {
  server?.child.kill('SIGTERM');
});

test('GET / 返回 HTML 与安全响应头', async () => {
  const response = await fetch(`${server.base}/`);
  assert.equal(response.status, 200);
  assert.match(response.headers.get('content-type') ?? '', /text\/html/);
  assert.match(response.headers.get('content-security-policy') ?? '', /default-src 'none'/);
  assert.equal(response.headers.get('x-content-type-options'), 'nosniff');
  assert.equal(response.headers.get('referrer-policy'), 'no-referrer');
  const body = await response.text();
  assert.match(body, /多级批注公开化/);
});

test('静态模块以 JS MIME 提供', async () => {
  const response = await fetch(`${server.base}/core.js`);
  assert.equal(response.status, 200);
  assert.match(response.headers.get('content-type') ?? '', /text\/javascript/);
});

test('HEAD 请求不返回正文', async () => {
  const response = await fetch(`${server.base}/app.js`, { method: 'HEAD' });
  assert.equal(response.status, 200);
  assert.equal((await response.text()).length, 0);
});

test('非 GET/HEAD 被 405 拒绝', async () => {
  const response = await fetch(`${server.base}/`, { method: 'POST', body: 'x' });
  assert.equal(response.status, 405);
  assert.equal(response.headers.get('allow'), 'GET, HEAD');
});

test('路径穿越被拒绝', async () => {
  for (const path of ['/../server.mjs', '/..%2fserver.mjs', '/%2e%2e/%2e%2e/server.mjs']) {
    const response = await fetch(`${server.base}${path}`);
    assert.ok([403, 404].includes(response.status), `${path} -> ${response.status}`);
  }
});

test('隐藏文件不可访问', async () => {
  const response = await fetch(`${server.base}/.git/config`);
  assert.equal(response.status, 404);
});

test('不存在文件返回 404', async () => {
  const response = await fetch(`${server.base}/nope.txt`);
  assert.equal(response.status, 404);
});

test('含空字节的请求被拒绝', async () => {
  const response = await fetch(`${server.base}/%00index.html`);
  assert.ok([400, 404].includes(response.status));
});
