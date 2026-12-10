import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from '../tools/server-lib.js';

test('静态服务器只暴露前端资源，且拒绝目录穿越', async () => {
  const srv = await createServer({});
  try {
    const root = await fetch(srv.origin + '/');
    assert.equal(root.status, 200);
    assert.match(root.headers.get('content-type'), /text\/html/);
    const html = await root.text();
    assert.match(html, /校准台/);

    for (const p of ['/app.js', '/styles.css']) {
      const r = await fetch(srv.origin + p);
      assert.equal(r.status, 200, p + ' 应可访问');
    }

    // 不应暴露测试与工具源码
    for (const p of ['/tests/e2e.test.js', '/tools/cdp.js', '/.git/config', '/package.json']) {
      const r = await fetch(srv.origin + p);
      assert.notEqual(r.status, 200, p + ' 不应可访问');
    }

    // 目录穿越
    const trav = await fetch(srv.origin + '/..%2f..%2fetc%2fpasswd');
    assert.ok(trav.status === 403 || trav.status === 404, '目录穿越应被拒绝，实际 ' + trav.status);

    // 只绑定回环地址
    assert.equal(srv.origin.startsWith('http://127.0.0.1:'), true);
  } finally {
    await srv.close();
  }
});
