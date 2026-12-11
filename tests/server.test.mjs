// 服务端防御性测试：白名单、目录穿越、内部材料不可达、安全响应头。
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from '../tools/serve.mjs';
import { isAllowedPath } from '../tools/allowlist.mjs';

let server;
let base;

before(async () => {
  server = createServer();
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  base = `http://127.0.0.1:${server.address().port}`;
});

after(async () => {
  await new Promise((resolve) => server.close(resolve));
});

test('入口页与静态资源可正常获取', async () => {
  for (const p of ['/', '/app/main.js', '/app/verify.js', '/app/registry.js', '/app/canonical.js', '/app/styles.css', '/data/manifest.json', '/data/notes.json']) {
    const r = await fetch(base + p, { redirect: 'manual' });
    assert.equal(r.status, 200, `${p} 应返回 200`);
    assert.match(r.headers.get('x-content-type-options') ?? '', /nosniff/);
    assert.equal(r.headers.get('cache-control'), 'no-store');
  }
});

test('首页带 CSP 且禁止内联脚本与外部资源', async () => {
  const r = await fetch(base + '/');
  const csp = r.headers.get('content-security-policy') ?? '';
  assert.match(csp, /default-src 'none'/);
  assert.match(csp, /script-src 'self'/);
  assert.match(csp, /connect-src 'self'/);
  assert.match(csp, /frame-ancestors 'none'/);
  assert.doesNotMatch(csp, /unsafe-inline|unsafe-eval/);
  assert.equal(r.headers.get('cross-origin-opener-policy'), 'same-origin');
  assert.equal(r.headers.get('x-frame-options'), 'DENY');
  assert.equal(r.headers.get('referrer-policy'), 'no-referrer');
});

test('路径穿越与编码变体全部 404', async () => {
  const attempts = [
    '/../fixtures/internal/signing-material.json',
    '/%2e%2e/fixtures/internal/signing-material.json',
    '/app/%2e%2e/%2e%2e/fixtures/internal/signing-material.json',
    '/..%2ffixtures%2finternal%2fsigning-material.json',
    '/fixtures/internal/signing-material.json',
    '/internal/signing-material.json',
    '/package.json',
    '/tools/serve.mjs',
    '/public/index.html',
    '/pub/../../fixtures/internal/signing-material.json',
    '/data/%00notes.json',
    '/app/../../package.json',
  ];
  for (const p of attempts) {
    const r = await fetch(base + p, { redirect: 'manual' });
    assert.equal(r.status, 404, `${p} 必须 404，实际 ${r.status}`);
    const text = await r.text();
    assert.doesNotMatch(text, /privateJwk/, `${p} 不得泄露内部材料`);
  }
});

test('内部发签资料不出现在任何可下载响应中', async () => {
  const { readFile } = await import('node:fs/promises');
  const internal = JSON.parse(await readFile(new URL('../fixtures/internal/signing-material.json', import.meta.url), 'utf8'));
  const needles = internal.keys.map((k) => k.privateJwk.d);
  const paths = ['/', '/data/manifest.json', '/data/notes.json', '/app/main.js', '/app/verify.js', '/app/registry.js', '/app/canonical.js'];
  for (const p of paths) {
    const text = await (await fetch(base + p)).text();
    for (const needle of needles) {
      assert.equal(text.includes(needle), false, `${p} 不得包含私钥片段`);
    }
  }
});

test('只允许 GET/HEAD，其他方法 405', async () => {
  for (const method of ['POST', 'PUT', 'DELETE', 'PATCH']) {
    const r = await fetch(base + '/', { method, body: method === 'POST' ? '{}' : undefined });
    assert.equal(r.status, 405);
    assert.match(r.headers.get('allow') ?? '', /GET/);
  }
  const head = await fetch(base + '/', { method: 'HEAD' });
  assert.equal(head.status, 200);
  assert.equal(await head.text(), '');
});

test('白名单函数拒绝未声明路径', () => {
  assert.equal(isAllowedPath('/'), 'index.html');
  assert.equal(isAllowedPath('/app/main.js'), 'app/main.js');
  assert.equal(isAllowedPath('/pub/some-org/abcDEF123_-x.json'), 'pub/some-org/abcDEF123_-x.json');
  assert.equal(isAllowedPath('/pub/some-org/../../x.json'), null);
  assert.equal(isAllowedPath('/pub/org/a/b.json'), null);
  assert.equal(isAllowedPath('/pub/org/a.txt'), null);
  assert.equal(isAllowedPath('/unknown.js'), null);
});
