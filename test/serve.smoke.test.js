// 一次性服务自检：启动静态服务 -> fetch 各路由 -> 断言 -> 自行退出。
// 运行：node --test test/serve.smoke.test.js
import assert from 'node:assert/strict';
import { describe, it, after } from 'node:test';
import { spawn } from 'node:child_process';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { connect } from 'node:net';

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const child = spawn(process.execPath, [join(root, 'serve.mjs')], {
  cwd: root,
  env: { ...process.env, PORT: '8124' },
});

let stderr = '';
child.stderr.on('data', (d) => {
  stderr += d.toString();
});

const base = 'http://127.0.0.1:8124';

// fetch 会在客户端归一化点段，无法模拟穿越载荷；用裸 TCP 发送原始请求行。
function rawRequest(requestTarget) {
  return new Promise((resolve, reject) => {
    const socket = connect(8124, '127.0.0.1', () => {
      socket.write(
        `GET ${requestTarget} HTTP/1.1\r\nHost: 127.0.0.1:8124\r\nConnection: close\r\n\r\n`,
      );
    });
    let data = '';
    socket.on('data', (chunk) => {
      data += chunk.toString('utf8');
    });
    socket.on('end', () => resolve(data));
    socket.on('error', reject);
  });
}

async function waitReady(deadline = Date.now() + 4000) {
  while (Date.now() < deadline) {
    try {
      const res = await fetch(base + '/index.html');
      if (res.ok) return;
    } catch {
      await new Promise((r) => setTimeout(r, 80));
    }
  }
  throw new Error('静态服务未在时限内就绪 ' + stderr);
}

after(() => child.kill('SIGTERM'));

describe('本地静态服务自检', () => {
  it('页面与 ES 模块以正确 MIME 返回', async () => {
    await waitReady();
    const index = await fetch(base + '/');
    assert.equal(index.status, 200);
    assert.match(index.headers.get('content-type'), /text\/html/);
    const html = await index.text();
    assert.ok(html.includes('编辑页'));

    const mod = await fetch(base + '/src/model.js');
    assert.equal(mod.status, 200);
    assert.match(mod.headers.get('content-type'), /javascript/);

    const tests = await fetch(base + '/browser-tests.html');
    assert.equal(tests.status, 200);

    const pub = await fetch(base + '/public.html');
    assert.equal(pub.status, 200);
    assert.ok((await pub.text()).includes('公开浏览器窗'));
  });

  it('路径穿越被拒绝，不返回工作区外文件', async () => {
    // 编码点段/分隔符在归一化前即被拦截。
    const encoded = await rawRequest('/%2e%2e/%2e%2e/package.json');
    assert.match(encoded, /^HTTP\/1\.1 403/);
    const encodedSlash = await rawRequest('/..%2f..%2fpackage.json');
    assert.match(encodedSlash, /^HTTP\/1\.1 403/);

    // 明文点段经解析后仍被限制在工作区内：返回的是工作区自己的文件，不是上级目录文件。
    const plain = await rawRequest('/../../package.json');
    assert.match(plain, /^HTTP\/1\.1 200/);
    assert.ok(plain.includes('feedback-studio-track-changes'));
  });

  it('不存在的路径返回 404', async () => {
    const missing = await fetch(base + '/no-such-file.html');
    assert.equal(missing.status, 404);
  });
});
