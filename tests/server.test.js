'use strict';

const test = require('node:test');
const assert = require('node:assert');
const { start } = require('../server.js');

test('静态服务器返回页面与 404', async () => {
  const { server, url } = await start(0);
  try {
    const res = await fetch(url);
    assert.strictEqual(res.status, 200);
    assert.match(res.headers.get('content-type') || '', /text\/html/);
    const body = await res.text();
    assert.match(body, /id="track"/, '页面应包含轨道');
    assert.match(body, /id="readout"/, '页面应包含读数');

    const missing = await fetch(url + 'nope.txt');
    assert.strictEqual(missing.status, 404);

    const post = await fetch(url, { method: 'POST' });
    assert.strictEqual(post.status, 405);

    // 路径穿越不应读出仓库外文件。
    const traversal = await fetch(url + '..%2Fserver.js');
    assert.ok(traversal.status === 404 || traversal.status === 400, '穿越路径应被拒绝');
  } finally {
    await new Promise((r) => server.close(r));
  }
});
