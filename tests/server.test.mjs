import test from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import { startServer } from '../server.mjs';

function request(port, { method = 'GET', path = '/', headers = {} } = {}) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port, method, path, headers }, (res) => {
      const chunks = [];
      res.on('data', (chunk) => chunks.push(chunk));
      res.on('end', () =>
        resolve({ status: res.statusCode, headers: res.headers, body: Buffer.concat(chunks).toString('utf8') }),
      );
    });
    req.on('error', reject);
    req.end();
  });
}

test('静态服务：只监听回环地址并提供合成样例', async (t) => {
  const logLines = [];
  const instance = await startServer({ port: 0, log: (line) => logLines.push(line) });
  t.after(() => instance.close());

  assert.equal(instance.host, '127.0.0.1');
  assert.ok(instance.port > 0);

  const index = await request(instance.port, { path: '/' });
  assert.equal(index.status, 200);
  assert.match(index.headers['content-type'], /text\/html/);
  assert.match(index.body, /展陈壳/);
  assert.match(index.body, /id="stage"/);

  const shellJs = await request(instance.port, { path: '/assets/shell.js' });
  assert.equal(shellJs.status, 200);
  assert.match(shellJs.headers['content-type'], /javascript/);

  const config = await request(instance.port, { path: '/shared/embed-config.js' });
  assert.equal(config.status, 200);
  assert.match(config.body, /narration/);

  for (const leaf of [
    '/previews/narration-primary.html',
    '/previews/narration-secondary.html',
    '/previews/attribution-primary.html',
    '/previews/attribution-secondary.html',
  ]) {
    const res = await request(instance.port, { path: leaf });
    assert.equal(res.status, 200, `${leaf} 应可访问`);
    assert.match(res.body, /id="signature"/, `${leaf} 应包含签名节点`);
  }
});

test('静态服务：安全响应头齐全', async (t) => {
  const instance = await startServer({ port: 0 });
  t.after(() => instance.close());

  const res = await request(instance.port, { path: '/index.html' });
  assert.equal(res.status, 200);
  assert.equal(res.headers['x-content-type-options'], 'nosniff');
  assert.equal(res.headers['referrer-policy'], 'no-referrer');
  assert.equal(res.headers['cache-control'], 'no-store');
  assert.equal(res.headers['cross-origin-resource-policy'], 'same-origin');
  assert.match(res.headers['content-security-policy'], /default-src 'self'/);
  assert.match(res.headers['content-security-policy'], /frame-ancestors 'self'/);
  assert.match(res.headers['content-security-policy'], /connect-src 'none'/);
  assert.match(res.headers['content-security-policy'], /object-src 'none'/);
});

test('静态服务：拒绝路径穿越、隐藏文件与非 GET/HEAD 方法', async (t) => {
  const instance = await startServer({ port: 0 });
  t.after(() => instance.close());

  const deniedPaths = [
    '/../server.mjs',
    '/%2e%2e/server.mjs',
    '/%2e%2e%2fserver.mjs',
    '/assets/../server.mjs',
    '/assets/%2e%2e/server.mjs',
    '/.git/config',
    '/assets/.shell.css',
    '/web/../../server.mjs',
    '/%00index.html',
    '/assets%5c..%5cserver.mjs',
    '/previews/',
    '/does-not-exist.html',
  ];

  for (const path of deniedPaths) {
    const res = await request(instance.port, { path });
    assert.equal(res.status, 404, `${path} 应被拒绝`);
    assert.doesNotMatch(res.body, /startServer|createStaticServer/, `${path} 不得泄露源码`);
  }

  const post = await request(instance.port, { method: 'POST', path: '/index.html' });
  assert.equal(post.status, 405);
  assert.equal(post.headers.allow, 'GET, HEAD');

  const del = await request(instance.port, { method: 'DELETE', path: '/index.html' });
  assert.equal(del.status, 405);
});

test('静态服务：HEAD 不返回响应体，未知路径不泄露目录信息', async (t) => {
  const instance = await startServer({ port: 0 });
  t.after(() => instance.close());

  const head = await request(instance.port, { method: 'HEAD', path: '/index.html' });
  assert.equal(head.status, 200);
  assert.equal(head.body, '');
  assert.ok(Number(head.headers['content-length']) > 0);

  const missing = await request(instance.port, { path: '/nope/' });
  assert.equal(missing.status, 404);
  assert.equal(missing.body, 'Not Found');
});

test('静态服务：HTTP 请求本身不留外部依赖', async (t) => {
  const instance = await startServer({ port: 0 });
  t.after(() => instance.close());

  for (const leaf of ['/assets/shell.css', '/assets/leaf.css', '/assets/group.css']) {
    const res = await request(instance.port, { path: leaf });
    assert.equal(res.status, 200, leaf);
    assert.doesNotMatch(res.body, /https?:\/\//, `${leaf} 不应引用外部地址`);
  }
  for (const script of ['/assets/shell.js', '/assets/group.js', '/previews/leaf.js', '/shared/exhibit.js']) {
    const res = await request(instance.port, { path: script });
    assert.equal(res.status, 200, script);
    assert.doesNotMatch(res.body, /https?:\/\/(?!127\.0\.0\.1)/, `${script} 不应引用外部地址`);
  }
});
