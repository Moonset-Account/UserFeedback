import test, { before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { once } from 'node:events';

import { createServer } from '../server.mjs';
import { buildSite } from '../tools/build-blocks.mjs';
import { connect, launchChrome, openPage } from './helpers/browser.mjs';

let browser;
let cdp;
let server;
let origin;
let workDir;

before(async () => {
  workDir = fs.mkdtempSync(path.join(os.tmpdir(), 'press-race-'));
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

test('规则：点击后立即再点，最终状态为收起，不会被迟到结果重新弹开', async () => {
  const page = await openPage(cdp);
  try {
    await page.goto(`${origin}/entry/R1/`);
    await page.waitUntil('document.documentElement.dataset.entryReady === "true"');

    // 同一任务内点击两次：首次点击启动异步取块，第二次点击应立即收起
    await page.evaluate(`(() => {
      const btn = document.getElementById("toggle");
      btn.click();
      btn.click();
      return true;
    })()`);

    await page.waitUntil('window.__press.snapshot().blockRequests === 2', {
      label: '两块请求已发出',
    });
    // 给迟到结果充分的落地时间
    await new Promise((resolve) => setTimeout(resolve, 400));

    const snapshot = await page.evaluate('window.__press.snapshot()');
    assert.equal(snapshot.open, false, '校签应保持收起');
    assert.equal(await page.evaluate('document.getElementById("pane").hidden'), true);
    assert.equal(snapshot.opens, 1, '一次打开 + 一次收起');

    // 结果已被缓存，再打开不再取块
    await page.evaluate('document.getElementById("toggle").click()');
    await page.waitUntil('window.__press.snapshot().open === true');
    const after = await page.evaluate('window.__press.snapshot()');
    assert.equal(after.blockRequests, 2);
    assert.equal(after.paneRev, 'R1');
  } finally {
    await page.close();
  }
});

test('规则：快速连点六次（三开三关）后状态与请求数自洽', async () => {
  const page = await openPage(cdp);
  try {
    await page.goto(`${origin}/entry/R2/`);
    await page.waitUntil('document.documentElement.dataset.entryReady === "true"');

    for (let i = 0; i < 3; i += 1) {
      await page.evaluate('document.getElementById("toggle").click()');
      await page.waitUntil('window.__press.snapshot().open === true');
      await page.evaluate('document.getElementById("toggle").click()');
      await page.waitUntil('window.__press.snapshot().open === false');
    }
    await page.evaluate('document.getElementById("toggle").click()');
    await page.waitUntil('window.__press.snapshot().open === true');

    const snapshot = await page.evaluate('window.__press.snapshot()');
    assert.equal(snapshot.open, true);
    assert.equal(snapshot.blockRequests, 2, '全程最多取两块');
    assert.equal(snapshot.blockBytes, 8192);
    assert.equal(page.blockRequests().length, 2);
  } finally {
    await page.close();
  }
});
