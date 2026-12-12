import test, { before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { once } from 'node:events';

import { createServer } from '../server.mjs';
import { buildSite } from '../tools/build-blocks.mjs';
import { BLOCK_BYTES, makeRelease } from '../lib/blocks.mjs';
import { connect, launchChrome, openPage } from './helpers/browser.mjs';

let browser;
let cdp;
let server;
let origin;
let workDir;
let releaseDir;

before(async () => {
  workDir = fs.mkdtempSync(path.join(os.tmpdir(), 'press-cross-'));
  releaseDir = path.join(workDir, 'releases');
  buildSite({ publicDir: workDir, releaseDir });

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

async function openEntry(rev) {
  const page = await openPage(cdp);
  await page.goto(`${origin}/entry/${rev}/`);
  await page.waitUntil('document.documentElement.dataset.entryReady === "true"');
  return page;
}

test('R1 入口被喂 R2 的两块：拒绝打开校签且不展示旧版内容', async () => {
  const r2 = makeRelease('R2');
  const backup = new Map();
  for (const kind of ['layout', 'verify']) {
    const file = path.join(releaseDir, `R1.${kind}.bin`);
    backup.set(kind, fs.readFileSync(file));
    fs.writeFileSync(file, r2[kind]);
  }

  const page = await openEntry('R1');
  try {
    await page.evaluate('document.getElementById("toggle").click()');
    await page.waitUntil('window.__press.snapshot().lastError !== null', {
      label: '拒绝状态',
    });
    const snapshot = await page.evaluate('window.__press.snapshot()');
    assert.equal(snapshot.open, false, '校签不得打开');
    assert.equal(snapshot.paneRev, null, '不得残留任何版式渲染');
    assert.equal(await page.evaluate('document.getElementById("pane").hidden'), true);
    assert.equal(await page.evaluate('document.getElementById("pane-error").hidden'), false);

    const listed = await page.evaluate(
      'Array.from(document.querySelectorAll("#pane-error-list li")).map((li) => li.textContent).join("\\n")',
    );
    assert.match(listed, /ENTRY_REV_MISMATCH/);
    assert.match(listed, /LAYOUT_HASH_MISMATCH|CATALOG_/);
    assert.equal(await page.evaluate('document.querySelectorAll("#pane-cells .cell").length'), 0);
    assert.match(snapshot.lastError, /ENTRY_REV_MISMATCH/);

    // 入口本身未被改写
    assert.equal(
      await page.evaluate('document.getElementById("fs-rev").textContent'),
      'R1',
    );
    assert.equal(
      await page.evaluate('document.getElementById("entry-rev-badge").textContent'),
      '本页入口 R1 · 第 1 代',
    );
  } finally {
    for (const [kind, bytes] of backup) {
      fs.writeFileSync(path.join(releaseDir, `R1.${kind}.bin`), bytes);
    }
    await page.close();
  }
});

test('R1 版式块 + R2 校验块（半代混装）：拒绝且不缓存为已校验', async () => {
  const r1 = makeRelease('R1');
  const r2 = makeRelease('R2');
  const verifyFile = path.join(releaseDir, 'R1.verify.bin');
  const backup = fs.readFileSync(verifyFile);
  fs.writeFileSync(verifyFile, r2.verify);

  const page = await openEntry('R1');
  try {
    await page.evaluate('document.getElementById("toggle").click()');
    await page.waitUntil('window.__press.snapshot().lastError !== null');
    const snapshot = await page.evaluate('window.__press.snapshot()');
    assert.equal(snapshot.open, false);
    assert.equal(snapshot.verifiedRev, null, '失败结果不得被内存缓存');

    const listed = await page.evaluate(
      'Array.from(document.querySelectorAll("#pane-error-list li")).map((li) => li.textContent).join("\\n")',
    );
    assert.match(listed, /PAIR_REV_MISMATCH/);
    assert.match(listed, /LAYOUT_HASH_MISMATCH/);
  } finally {
    fs.writeFileSync(verifyFile, backup);
    await page.close();
  }
});

test('块被截断为 4095 字节：拒绝且不渲染功能正文', async () => {
  const layoutFile = path.join(releaseDir, 'R2.layout.bin');
  const backup = fs.readFileSync(layoutFile);
  fs.writeFileSync(layoutFile, backup.subarray(0, BLOCK_BYTES - 1));

  const page = await openEntry('R2');
  try {
    await page.evaluate('document.getElementById("toggle").click()');
    await page.waitUntil('window.__press.snapshot().lastError !== null');
    const listed = await page.evaluate(
      'Array.from(document.querySelectorAll("#pane-error-list li")).map((li) => li.textContent).join("\\n")',
    );
    assert.match(listed, /LAYOUT_SIZE/);
    assert.equal(await page.evaluate('document.getElementById("pane").hidden'), true);
    assert.equal(await page.evaluate('document.querySelectorAll("#pane-cells .cell").length'), 0);
  } finally {
    fs.writeFileSync(layoutFile, backup);
    await page.close();
  }
});

test('块缺失（404）：拒绝打开，状态可读，不抛未捕获异常', async () => {
  const layoutFile = path.join(releaseDir, 'R2.layout.bin');
  const backup = fs.readFileSync(layoutFile);
  fs.rmSync(layoutFile);

  const page = await openEntry('R2');
  const exceptions = [];
  cdp.on('Runtime.exceptionThrown', (params, sid) => {
    if (sid === page.sessionId) exceptions.push(params);
  });
  try {
    await page.evaluate('document.getElementById("toggle").click()');
    await page.waitUntil('window.__press.snapshot().lastError === "FETCH_FAILED"');
    const snapshot = await page.evaluate('window.__press.snapshot()');
    assert.equal(snapshot.open, false);
    assert.match(snapshot.status, /取 layout 块失败：HTTP 404/);
    assert.equal(exceptions.length, 0, JSON.stringify(exceptions));
  } finally {
    fs.writeFileSync(layoutFile, backup);
    await page.close();
  }
});
