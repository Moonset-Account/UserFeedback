import test, { before, after } from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { once } from 'node:events';

import { createServer } from '../server.mjs';
import { connect, launchChrome, openPage } from './helpers/browser.mjs';

// 使用仓库内 public/ 的已提交产物（等同 `node server.mjs` 的服务内容），
// 验证交付物本身可用，而不是只验证临时构建目录。
let browser;
let cdp;
let server;
let origin;

before(async () => {
  server = createServer();
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  origin = `http://127.0.0.1:${server.address().port}`;
  browser = await launchChrome();
  cdp = connect(browser.wsUrl);
  await cdp.ready;
});

after(async () => {
  cdp?.close();
  await browser?.close();
  if (server) await new Promise((resolve) => server.close(resolve));
});

test('交付物：仓库内 public/ 可被静态服务直接打开并完成同代校验', async () => {
  for (const rev of ['R1', 'R2']) {
    const page = await openPage(cdp);
    try {
      await page.goto(`${origin}/entry/${rev}/`);
      await page.waitUntil('document.documentElement.dataset.entryReady === "true"');
      assert.equal(page.blockRequests().length, 0, `${rev} 首屏不得取块`);

      await page.click('#toggle');
      await page.waitUntil(
        `window.__press.snapshot().open && window.__press.snapshot().paneRev === ${JSON.stringify(rev)}`,
      );
      const snapshot = await page.evaluate('window.__press.snapshot()');
      assert.equal(snapshot.blockBytes, 8192);
      assert.equal(snapshot.blockRequests, 2);

      const sizes = await page.blockResponseSizes();
      assert.deepEqual(
        sizes.map((s) => path.basename(new URL(s.url).pathname)).sort(),
        [`${rev}.layout.bin`, `${rev}.verify.bin`],
      );
      assert.ok(sizes.every((s) => s.bytes === 4096));
    } finally {
      await page.close();
    }
  }
});

test('交付物：索引页列出两代入口', async () => {
  const response = await fetch(`${origin}/`);
  assert.equal(response.status, 200);
  const html = await response.text();
  assert.match(html, /href="\/entry\/R1\/"/);
  assert.match(html, /href="\/entry\/R2\/"/);
});
