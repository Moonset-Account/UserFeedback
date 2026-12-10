import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from '../server.mjs';

function listen(server) {
  return new Promise((resolve) => server.listen(0, '127.0.0.1', () => resolve(server.address().port)));
}

async function get(port, pathname, { follow = true } = {}) {
  let current = pathname;
  for (let hop = 0; hop < 5; hop += 1) {
    const res = await fetch(`http://127.0.0.1:${port}${current}`, { redirect: 'manual' });
    if (follow && [301, 302, 303, 307, 308].includes(res.status)) {
      current = res.headers.get('location');
      continue;
    }
    const body = await res.text();
    return { status: res.status, type: res.headers.get('content-type'), location: res.headers.get('location'), body };
  }
  throw new Error('重定向次数过多');
}

test('静态服务器：页面、脚本与样式可访问，且内容类型正确', async () => {
  const server = createServer();
  const port = await listen(server);
  try {
    const slash = await get(port, '/', { follow: false });
    assert.equal(slash.status, 302, '根路径应跳转到 /public/index.html');
    assert.equal(slash.location, '/public/index.html');

    const index = await get(port, '/public/index.html');
    assert.equal(index.status, 200);
    assert.match(index.type, /text\/html/);
    assert.match(index.body, /打印窗校签/);

    const root = await get(port, '/');
    assert.equal(root.status, 200);
    assert.match(root.type, /text\/html/);
    assert.match(root.body, /打印窗校签/);

    const app = await get(port, '/public/app.js');
    assert.equal(app.status, 200);
    assert.match(app.type, /text\/javascript/);
    assert.match(app.body, /__badgeApp/);

    const css = await get(port, '/public/styles.css');
    assert.equal(css.status, 200);
    assert.match(css.type, /text\/css/);

    const hub = await get(port, '/src/badge-hub.js');
    assert.equal(hub.status, 200);
    assert.match(hub.body, /export class BadgeHub/);

    const selftest = await get(port, '/public/selftest.html');
    assert.equal(selftest.status, 200);
    assert.match(selftest.body, /浏览器自检/);

    const selftestJs = await get(port, '/public/selftest.js');
    assert.equal(selftestJs.status, 200);
    assert.match(selftestJs.type, /text\/javascript/);
  } finally {
    server.close();
  }
});

test('静态服务器边界：未知路径 404，目录穿越 403/404，畸形 URL 400', async () => {
  const server = createServer();
  const port = await listen(server);
  try {
    const missing = await get(port, '/no-such-file.js');
    assert.equal(missing.status, 404);

    const traversal = await get(port, '/%2e%2e/%2e%2e/%2e%2e/etc/passwd');
    assert.ok([403, 404].includes(traversal.status), `穿越请求状态 ${traversal.status}`);

    const malformed = await fetch(`http://127.0.0.1:${port}/%E0%A4%A`);
    assert.equal(malformed.status, 400);
  } finally {
    server.close();
  }
});
