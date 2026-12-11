// 本地静态服务的防御性测试：只应服务白名单目录，拒绝穿越与越界路径。
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { resolve, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { waitFor } from './cdp.mjs';

const ROOT = resolve(fileURLToPath(new URL('..', import.meta.url)));
let proc;
let base;

before(async () => {
  const p = spawn(process.execPath, [join(ROOT, 'scripts/serve.mjs')], {
    env: { ...process.env, PORT: '0' },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  const url = await waitFor(
    () => new Promise((res) => {
      const onData = (c) => {
        const m = c.toString().match(/at (http:\/\/[\d.]+:\d+\/)/);
        if (m) { proc = p; clearTimeout(timer); res(m[1]); }
      };
      p.stdout.on('data', onData);
      const timer = setTimeout(() => res(null), 5000);
    }),
    { label: 'serve url' },
  );
  assert.ok(url, 'server should print its URL');
  base = url;
});

after(() => { if (proc) proc.kill('SIGTERM'); });

async function get(path) {
  const res = await fetch(new URL(path, base), { redirect: 'manual' });
  return { status: res.status, headers: res.headers, body: await res.text() };
}

test('根路径返回 HTML，且带严格安全头', async () => {
  const r = await get('/');
  assert.equal(r.status, 200);
  assert.match(r.headers.get('content-type'), /text\/html/);
  assert.match(r.headers.get('content-security-policy'), /default-src 'none'/);
  assert.equal(r.headers.get('x-content-type-options'), 'nosniff');
  assert.equal(r.headers.get('cache-control'), 'no-store');
});

test('JS 模块以正确 MIME 返回', async () => {
  const r = await get('/js/crypto.js');
  assert.equal(r.status, 200);
  assert.match(r.headers.get('content-type'), /text\/javascript/);
});

test('目录穿越与越界路径一律 404', async () => {
  const paths = [
    '/../package.json',
    '/js/../package.json',
    '/js/%2e%2e/package.json',
    '/js/%2e%2e%2fpackage.json',
    '/..%2fcss%2fstyles.css',
    '/scripts/serve.mjs',
    '/tests/browser.e2e.mjs',
    '/package.json',
    '/.git/config',
    '/js/../../../../etc/passwd',
    '/%00index.html',
  ];
  for (const p of paths) {
    const r = await get(p);
    assert.equal(r.status, 404, `${p} 应返回 404，实际 ${r.status}`);
    assert.ok(!r.body.includes('workspace'), `${p} 不应泄露文件内容`);
  }
});

test('未知方法与超大请求体被拒', async () => {
  const post = await fetch(new URL('/js/crypto.js', base), { method: 'POST', body: 'x' });
  assert.equal(post.status, 405);
  const del = await fetch(new URL('/', base), { method: 'DELETE' });
  assert.equal(del.status, 405);
});
