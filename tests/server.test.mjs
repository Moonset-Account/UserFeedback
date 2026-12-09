// Integration tests for the localhost static entry: every asset the browser
// entry and browser-test page import must be served with a JavaScript/HTML/
// SVG/JSON MIME type, and missing/escaped paths must not be served.
import { test, after } from 'node:test';
import assert from 'node:assert/strict';
import { createStaticServer, safeResolvePath } from '../scripts/serve.mjs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { dirname } from 'node:path';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const server = createStaticServer(root);

await new Promise((resolveListen) => server.listen(0, '127.0.0.1', resolveListen));
const port = server.address().port;
const base = `http://127.0.0.1:${port}`;
after(() => new Promise((close) => server.close(close)));

test('静态服务：浏览器入口、ES 模块、样式、测试页与合成样例均 200 且 MIME 正确', async () => {
  const cases = [
    ['/', 200, 'text/html', '图例矢量片段合并'],
    ['/index.html', 200, 'text/html', 'src/app/app.js'],
    ['/src/styles.css', 200, 'text/css', ':root'],
    ['/src/app/app.js', 200, 'text/javascript', 'mergeLegendFragments'],
    ['/src/app/browser-checks.js', 200, 'text/javascript', 'runBrowserChecks'],
    ['/src/core/svg-parse.js', 200, 'text/javascript', 'parseSvg'],
    ['/src/core/legend-merge.js', 200, 'text/javascript', 'mergeLegendFragments'],
    ['/src/core/verify-export.js', 200, 'text/javascript', 'verifyExportAgainstFragments'],
    ['/src/core/synthetic-fixtures.js', 200, 'text/javascript', 'createLegendSet'],
    ['/tests/browser-tests.html', 200, 'text/html', 'browser-checks.js'],
    ['/data/legends-32.json', 200, 'application/json', '"fragments"'],
    ['/data/legends-45.json', 200, 'application/json', '"fragments"'],
    ['/data/boundary.json', 200, 'application/json', '"name": "boundary"'],
    ['/samples/buggy-export-32.svg', 200, 'image/svg+xml', '<svg'],
    ['/README.md', 200, 'text/markdown', 'ink'],
  ];

  for (const [pathname, expectedStatus, mimePart, bodyHint] of cases) {
    const res = await fetch(`${base}${pathname}`);
    assert.equal(res.status, expectedStatus, `status for ${pathname}`);
    const contentType = res.headers.get('content-type') ?? '';
    assert.ok(contentType.includes(mimePart), `${pathname} content-type=${contentType} expected ${mimePart}`);
    const body = await res.text();
    assert.ok(body.includes(bodyHint), `${pathname} should contain ${JSON.stringify(bodyHint)}`);
  }
});

test('静态服务：缺失文件 404，路径穿越被规范化/拒绝', async () => {
  const missing = await fetch(`${base}/does-not-exist.json`);
  assert.equal(missing.status, 404);

  // Dot segments are normalized by the URL client; the server-side guard also
  // rejects any resolved path outside the workspace root.
  assert.equal(safeResolvePath(root, '/../../etc/passwd'), null);
  assert.equal(safeResolvePath(root, '/src/core/legend-merge.js'), resolve(root, 'src/core/legend-merge.js'));

  const traversal = await fetch(`${base}/..%2f..%2f..%2fetc%2fpasswd`);
  assert.ok([400, 404].includes(traversal.status), `traversal status=${traversal.status}`);
  const text = await traversal.text();
  assert.ok(!text.includes('root:'), 'must not serve system files');
});

test('静态服务：HEAD 请求返回头且无 body，405 拒绝 POST', async () => {
  const head = await fetch(`${base}/index.html`, { method: 'HEAD' });
  assert.equal(head.status, 200);
  assert.ok((head.headers.get('content-type') ?? '').includes('text/html'));

  const post = await fetch(`${base}/index.html`, { method: 'POST' });
  assert.equal(post.status, 405);
});
