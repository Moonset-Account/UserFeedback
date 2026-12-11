import { test } from 'node:test';
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { createStaticServer } from '../server.mjs';

async function start(t) {
  const server = createStaticServer();
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => new Promise((resolve) => server.close(resolve)));
  const { port } = server.address();
  return `http://127.0.0.1:${port}`;
}

test('serves the browser entry with the expected content type', async (t) => {
  const base = await start(t);
  const res = await fetch(`${base}/`);
  assert.equal(res.status, 200);
  assert.match(res.headers.get('content-type'), /text\/html/);
  const html = await res.text();
  assert.match(html, /src="\.\/src\/app\.mjs"/);
});

test('serves the ES modules and the core source', async (t) => {
  const base = await start(t);
  for (const path of ['/src/app.mjs', '/src/core.mjs', '/server.mjs']) {
    const res = await fetch(`${base}${path}`);
    assert.equal(res.status, 200, path);
    assert.match(res.headers.get('content-type'), /javascript/, path);
    assert.equal(res.headers.get('x-content-type-options'), 'nosniff');
  }
});

test('rejects traversal, encoded traversal, dotfiles and unknown paths', async (t) => {
  const base = await start(t);
  for (const path of [
    '/..%2f..%2fetc%2fpasswd',
    '/%2e%2e/%2e%2e/etc/passwd',
    '/.git/config',
    '/nope.js',
  ]) {
    const res = await fetch(`${base}${path}`, { redirect: 'manual' });
    assert.ok([403, 404].includes(res.status), `${path} -> ${res.status}`);
  }
});

test('allows only GET and HEAD', async (t) => {
  const base = await start(t);
  const post = await fetch(`${base}/`, { method: 'POST' });
  assert.equal(post.status, 405);
  assert.equal(post.headers.get('allow'), 'GET, HEAD');

  const head = await fetch(`${base}/index.html`, { method: 'HEAD' });
  assert.equal(head.status, 200);
  assert.equal(await head.text(), '');
});
