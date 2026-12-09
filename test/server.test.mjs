import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createStaticServer } from '../scripts/serve.mjs';
import { ROOT } from './helpers.mjs';

function startServer() {
  const server = createStaticServer(ROOT);
  return new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => resolve(server));
  });
}

test('静态服务器：入口、map、原稿与健康检查均可经 localhost HTTP 获取', async () => {
  const server = await startServer();
  const { port } = server.address();
  const base = `http://127.0.0.1:${port}`;
  try {
    const indexRes = await fetch(`${base}/`);
    assert.equal(indexRes.status, 200);
    assert.match(indexRes.headers.get('content-type'), /text\/html/);
    const indexHtml = await indexRes.text();
    assert.ok(indexHtml.includes('src/app/main.js'), 'index.html 引用浏览器入口模块');

    const mapRes = await fetch(`${base}/data/bundle.js.map`);
    assert.equal(mapRes.status, 200);
    assert.match(mapRes.headers.get('content-type'), /application\/json/);
    const map = await mapRes.json();
    assert.equal(map.version, 3);
    assert.ok(map.mappings.includes('kBAEA'));

    const jiaRes = await fetch(`${base}/data/jia.js`);
    assert.equal(jiaRes.status, 200);
    const jiaText = await jiaRes.text();
    assert.equal(new TextEncoder().encode(jiaText).length, 128);

    const health = await fetch(`${base}/__health`);
    assert.equal(health.status, 200);
    assert.deepEqual(await health.json(), { ok: true, root: ROOT });

    const missing = await fetch(`${base}/data/nope.js`);
    assert.equal(missing.status, 404);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
});

test('静态服务器：拒绝路径穿越与非 GET 方法', async () => {
  const server = await startServer();
  const { port } = server.address();
  const base = `http://127.0.0.1:${port}`;
  try {
    const traversal = await fetch(`${base}/%2e%2e%2f%2e%2e%2fpackage.json`);
    assert.ok([400, 404].includes(traversal.status), `穿越请求应被拒，实际 ${traversal.status}`);
    const body = await traversal.text();
    assert.ok(!body.includes('"name"'), '不得返回根目录之外的 package.json');

    const post = await fetch(`${base}/data/jia.js`, { method: 'POST' });
    assert.equal(post.status, 405);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
});
