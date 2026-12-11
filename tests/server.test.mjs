import test from 'node:test';
import assert from 'node:assert/strict';
import { createStaticServer, ROOT } from '../scripts/serve.mjs';

async function withServer(callback) {
  const server = createStaticServer(ROOT);
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  const address = server.address();
  const baseUrl = `http://127.0.0.1:${address.port}`;
  try {
    await callback(baseUrl);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
}

test('Node static server serves the browser entry and public CSS with correct MIME types', async () => {
  await withServer(async (baseUrl) => {
    const indexResponse = await fetch(`${baseUrl}/index.html`);
    assert.equal(indexResponse.status, 200);
    assert.match(indexResponse.headers.get('content-type') ?? '', /text\/html/);
    const indexHtml = await indexResponse.text();
    assert.ok(indexHtml.includes('校样发布物'));
    assert.ok(indexHtml.includes('assets/css/base.css'));

    const cssResponse = await fetch(`${baseUrl}/assets/css/base.css`);
    assert.equal(cssResponse.status, 200);
    assert.match(cssResponse.headers.get('content-type') ?? '', /text\/css/);
    const css = await cssResponse.text();
    assert.ok(css.includes('content: "a/*合法*/b"'));
    assert.ok(!/INTERNAL[-_ ]?BATCH|内部打样批号/i.test(css));

    const reviewResponse = await fetch(`${baseUrl}/review.html?theme=dark`);
    assert.equal(reviewResponse.status, 200);
    assert.match(await reviewResponse.text(), /内审稿/);
  });
});

test('Node static server returns 404 for missing files and blocks path traversal', async () => {
  await withServer(async (baseUrl) => {
    const missing = await fetch(`${baseUrl}/assets/does-not-exist.css`);
    assert.equal(missing.status, 404);

    const traversal = await fetch(`${baseUrl}/%2e%2e/%2e%2e/%2e%2e/etc/passwd`);
    assert.ok([403, 404].includes(traversal.status), `unexpected status ${traversal.status}`);
    const body = await traversal.text();
    assert.ok(!body.includes('root:') || traversal.status === 403);
  });
});
