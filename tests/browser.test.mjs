import test, { before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { once } from 'node:events';

import { createServer } from '../server.mjs';
import { buildSite } from '../tools/build-blocks.mjs';
import { BLOCK_BYTES } from '../lib/blocks.mjs';
import { connect, launchChrome, openPage } from './helpers/browser.mjs';

const ENTRY_READY = 'document.documentElement.dataset.entryReady === "true"';
const SNAPSHOT = 'window.__press && window.__press.snapshot()';

let browser;
let cdp;
let server;
let origin;
let workDir;

before(async () => {
  workDir = fs.mkdtempSync(path.join(os.tmpdir(), 'press-e2e-'));
  buildSite({ publicDir: workDir, releaseDir: path.join(workDir, 'releases') });

  server = createServer({ publicDir: workDir });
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
  if (workDir) fs.rmSync(workDir, { recursive: true, force: true, maxRetries: 5 });
});

async function newPage(rev) {
  const page = await openPage(cdp);
  await page.goto(`${origin}/entry/${rev}/`);
  await page.waitUntil(ENTRY_READY, { label: '入口脚本就绪' });
  return page;
}

async function toggle(page) {
  await page.click('#toggle');
}

async function waitOpen(page, expectedRev) {
  return page.waitUntil(
    `window.__press.snapshot().open === true && window.__press.snapshot().paneRev === ${JSON.stringify(expectedRev)}`,
    { label: `校签打开为 ${expectedRev}` },
  );
}

test('入口可读时两个可选块的请求数为零', async () => {
  const page = await newPage('R1');
  try {
    await new Promise((resolve) => setTimeout(resolve, 250));
    const snapshot = await page.evaluate(SNAPSHOT);
    assert.equal(snapshot.entryRev, 'R1');
    assert.equal(snapshot.blockRequests, 0);
    assert.equal(snapshot.blockBytes, 0);
    assert.equal(page.blockRequests().length, 0, JSON.stringify(page.blockRequests()));
    assert.equal(await page.evaluate('document.getElementById("pane").hidden'), true);
    assert.match(await page.evaluate('document.getElementById("status").textContent'), /尚未请求/);
  } finally {
    await page.close();
  }
});

test('打开校签只取本页同代两块，功能正文最多 8192 字节', async () => {
  const page = await newPage('R1');
  try {
    await toggle(page);
    await waitOpen(page, 'R1');

    const requests = page.blockRequests();
    assert.equal(requests.length, 2, JSON.stringify(requests));
    for (const request of requests) {
      assert.equal(new URL(request.url).origin, origin);
      assert.match(new URL(request.url).pathname, /^\/releases\/R1\.(layout|verify)\.bin$/);
    }
    assert.deepEqual(
      requests.map((r) => path.basename(new URL(r.url).pathname)).sort(),
      ['R1.layout.bin', 'R1.verify.bin'],
    );

    const sizes = await page.blockResponseSizes();
    assert.equal(sizes.length, 2);
    for (const item of sizes) {
      assert.equal(item.bytes, BLOCK_BYTES, `${item.url} 应传输 4096 字节`);
    }

    const snapshot = await page.evaluate(SNAPSHOT);
    assert.equal(snapshot.blockRequests, 2);
    assert.equal(snapshot.blockBytes, 8192);
    assert.equal(snapshot.paneRev, 'R1');
    assert.equal(snapshot.paneGeneration, '1');
    assert.equal(snapshot.paneLayoutId, 'LAY-R1-0001');
    assert.equal(await page.evaluate('document.getElementById("pane-bytes").textContent'), '8192 / 8192 字节');
    assert.equal(await page.evaluate('document.getElementById("pane").hidden'), false);
    assert.equal(await page.evaluate('document.querySelectorAll("#pane-cells .cell").length'), 3);
  } finally {
    await page.close();
  }
});

test('每页来回开关三次，累计仍为 2 次请求 / 8192 字节', async () => {
  const page = await newPage('R2');
  try {
    for (let round = 0; round < 3; round += 1) {
      await toggle(page);
      await waitOpen(page, 'R2');
      assert.equal(await page.evaluate('document.getElementById("pane").hidden'), false);
      await toggle(page);
      await page.waitUntil('window.__press.snapshot().open === false', { label: '校签收起' });
      assert.equal(await page.evaluate('document.getElementById("pane").hidden'), true);
    }

    const snapshot = await page.evaluate(SNAPSHOT);
    assert.equal(snapshot.opens, 3);
    assert.equal(snapshot.blockRequests, 2, '三次开关不得重复取块');
    assert.equal(snapshot.blockBytes, 8192);
    assert.equal(page.blockRequests().length, 2, JSON.stringify(page.blockRequests()));
    assert.equal(snapshot.paneRev, 'R2');
  } finally {
    await page.close();
  }
});

test('两个页签交错打开同一功能：各用本页入口的同代块，互不串代', async () => {
  const oldPage = await newPage('R1');
  const newPageTab = await newPage('R2');
  try {
    // 旧页先打开并保持不关
    await toggle(oldPage);
    await waitOpen(oldPage, 'R1');

    // 新页随后打开，旧页仍在打开状态
    await toggle(newPageTab);
    await waitOpen(newPageTab, 'R2');

    // 交错三开三关
    for (let round = 0; round < 3; round += 1) {
      await toggle(oldPage);
      await oldPage.waitUntil('window.__press.snapshot().open === false');
      await toggle(newPageTab);
      await newPageTab.waitUntil('window.__press.snapshot().open === false');
      await toggle(oldPage);
      await waitOpen(oldPage, 'R1');
      await toggle(newPageTab);
      await waitOpen(newPageTab, 'R2');
    }

    const oldSnapshot = await oldPage.evaluate(SNAPSHOT);
    const newSnapshot = await newPageTab.evaluate(SNAPSHOT);

    assert.equal(oldSnapshot.entryRev, 'R1');
    assert.equal(newSnapshot.entryRev, 'R2');
    assert.equal(oldSnapshot.paneRev, 'R1');
    assert.equal(newSnapshot.paneRev, 'R2');
    assert.equal(oldSnapshot.paneGeneration, '1');
    assert.equal(newSnapshot.paneGeneration, '2');
    assert.equal(oldSnapshot.paneLayoutId, 'LAY-R1-0001');
    assert.equal(newSnapshot.paneLayoutId, 'LAY-R2-0002');

    assert.equal(oldSnapshot.blockRequests, 2);
    assert.equal(newSnapshot.blockRequests, 2);
    assert.equal(oldSnapshot.blockBytes, 8192);
    assert.equal(newSnapshot.blockBytes, 8192);

    for (const [label, page, rev] of [
      ['旧页', oldPage, 'R1'],
      ['新页', newPageTab, 'R2'],
    ]) {
      const names = page.blockRequests().map((r) => path.basename(new URL(r.url).pathname));
      assert.deepEqual(
        names.sort(),
        [`${rev}.layout.bin`, `${rev}.verify.bin`],
        `${label} 只允许取 ${rev} 同代块，实际 ${names}`,
      );
    }
  } finally {
    await oldPage.close();
    await newPageTab.close();
  }
});

test('先开新页再开旧页，首屏与校签修订号保持一致', async () => {
  const newPageTab = await newPage('R2');
  try {
    await toggle(newPageTab);
    await waitOpen(newPageTab, 'R2');
    // 模拟“新页先拿到下一代入口”
    const oldPage = await newPage('R1');
    try {
      assert.equal(await newPageTab.evaluate('document.getElementById("pane-rev").textContent'), '同代 R2');
      await toggle(oldPage);
      await waitOpen(oldPage, 'R1');
      assert.equal(
        await newPageTab.evaluate('document.getElementById("pane-rev").textContent'),
        '同代 R2',
        '打开旧页不应改写新页校签',
      );
      assert.equal(
        await oldPage.evaluate('document.getElementById("entry-rev-badge").textContent'),
        '本页入口 R1 · 第 1 代',
      );
    } finally {
      await oldPage.close();
    }
  } finally {
    await newPageTab.close();
  }
});

test('页面脚本不会被外部修订号污染：入口数据与目录块一一对应', async () => {
  for (const rev of ['R1', 'R2']) {
    const page = await newPage(rev);
    try {
      const entry = await page.evaluate(
        'JSON.parse(document.getElementById("entry-data").textContent)',
      );
      assert.equal(entry.rev, rev);
      assert.equal(entry.blockBytes, 4096);
      assert.match(entry.catalog.layoutSha256, /^[0-9a-f]{64}$/);

      await toggle(page);
      await waitOpen(page, rev);
      const snapshot = await page.evaluate(SNAPSHOT);
      assert.equal(snapshot.paneRev, rev);
      assert.equal(
        await page.evaluate('document.getElementById("pane-layout-hash").textContent'),
        entry.catalog.layoutSha256,
      );
    } finally {
      await page.close();
    }
  }
});
