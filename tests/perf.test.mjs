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

let browser;
let cdp;
let server;
let origin;
let workDir;

const REV = 'R2';
// 本机 headless 渲染的性能预算，留足余量避免机器抖动误报。
const BUDGET = {
  entryLoadMs: 4000,
  firstPaintMs: 4000,
  openPaneMs: 4000,
  reopenMs: 500,
  featureBytes: BLOCK_BYTES * 2,
  underLoad: Boolean(process.env.PRESS_TEST_UNDER_LOAD),
};
// 全量并行执行时机器资源被多份 Chrome 分流，单独放宽首屏预算。
const UNDER_LOAD_BUDGET = { ...BUDGET, entryLoadMs: 15000, firstPaintMs: 15000 };

before(async () => {
  workDir = fs.mkdtempSync(path.join(os.tmpdir(), 'press-perf-'));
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

test('性能：入口首屏在预算内，且首屏零块请求', async () => {
  // 预热一次，排除 Chrome 首次导航的冷启动开销（与页面实现无关）。
  const warm = await openPage(cdp);
  await warm.goto(`${origin}/entry/${REV}/`);
  await warm.close();

  const page = await openPage(cdp);
  try {
    await page.goto(`${origin}/entry/${REV}/`);
    await page.waitUntil('document.documentElement.dataset.entryReady === "true"');

    const timings = await page.evaluate(`(() => {
      const paint = performance.getEntriesByType('paint');
      const fcp = paint.find((e) => e.name === 'first-contentful-paint');
      const nav = performance.getEntriesByType('navigation')[0] ?? null;
      return {
        fcp: fcp ? fcp.startTime : null,
        paintNames: paint.map((e) => e.name),
        domContentLoaded: nav ? nav.domContentLoadedEventEnd : null,
        loadEvent: nav ? nav.loadEventEnd : null,
        responseEnd: nav ? nav.responseEnd : null,
        bodyRendered: document.body.getBoundingClientRect().height > 0,
      };
    })()`);

    const budget = BUDGET.underLoad ? UNDER_LOAD_BUDGET : BUDGET;
    // 用页内 Navigation Timing 判定，避免 CDP 轮询与并发测试进程干扰读数。
    const readyMs = timings.domContentLoaded;
    assert.ok(
      readyMs !== null && readyMs < budget.entryLoadMs,
      `入口就绪（DOMContentLoaded）${readyMs}ms，超出预算 ${budget.entryLoadMs}ms`,
    );
    const firstPaint = timings.fcp ?? timings.loadEvent;
    assert.ok(
      firstPaint !== null && firstPaint < budget.firstPaintMs,
      `首屏渲染 ${firstPaint}ms（FCP 条目 ${JSON.stringify(timings.paintNames)}），` +
        `超出预算 ${budget.firstPaintMs}ms`,
    );
    assert.equal(timings.bodyRendered, true, '首屏正文应已渲染');
    assert.equal(page.blockRequests().length, 0, '首屏不得有块请求');

    console.log(
      `  入口就绪 ${Math.round(readyMs)}ms · 首屏 ${Math.round(firstPaint)}ms ` +
        `(FCP=${timings.fcp === null ? '缺失' : Math.round(timings.fcp)}) · 首屏块请求 0 次`,
    );
  } finally {
    await page.close();
  }
});

test('性能：首次打开校签只付两块往返，重复开关走内存缓存', async () => {
  const page = await openPage(cdp);
  try {
    await page.goto(`${origin}/entry/${REV}/`);
    await page.waitUntil('document.documentElement.dataset.entryReady === "true"');

    const openStarted = Date.now();
    await page.evaluate('document.getElementById("toggle").click()');
    await page.waitUntil(
      `window.__press.snapshot().open === true && window.__press.snapshot().verifiedRev === ${JSON.stringify(REV)}`,
      { label: '首次打开' },
    );
    const firstOpenMs = Date.now() - openStarted;
    assert.ok(firstOpenMs < BUDGET.openPaneMs, `首次打开 ${firstOpenMs}ms，超出预算`);
    assert.equal(page.blockRequests().length, 2);

    // 收起后连续重开，每次都应显著更快且不产生新请求
    const reopenTimes = [];
    for (let i = 0; i < 3; i += 1) {
      await page.evaluate('document.getElementById("toggle").click()');
      await page.waitUntil('window.__press.snapshot().open === false');
      const started = Date.now();
      await page.evaluate('document.getElementById("toggle").click()');
      await page.waitUntil(
        `window.__press.snapshot().open === true && window.__press.snapshot().paneRev === ${JSON.stringify(REV)}`,
      );
      reopenTimes.push(Date.now() - started);
    }
    for (const ms of reopenTimes) {
      assert.ok(ms < BUDGET.reopenMs, `重开耗时 ${ms}ms，超出预算`);
    }
    assert.equal(page.blockRequests().length, 2, '重开不得新增块请求');

    const snapshot = await page.evaluate('window.__press.snapshot()');
    assert.equal(snapshot.blockBytes, BUDGET.featureBytes);

    const textBytes = await page.evaluate(
      'new TextEncoder().encode(document.getElementById("pane").innerText).length',
    );
    assert.ok(
      textBytes < 20000,
      `校签正文渲染文本 ${textBytes} 字节，异常膨胀`,
    );

    console.log(
      `  首次打开 ${firstOpenMs}ms · 三次重开 ${reopenTimes.join('/')}ms · ` +
        `块流量 ${snapshot.blockBytes}B · 正文文本 ${textBytes}B`,
    );
  } finally {
    await page.close();
  }
});

test('性能：单个页签不会累积多余请求（三次开关共 2 个块请求）', async () => {
  const page = await openPage(cdp);
  try {
    await page.goto(`${origin}/entry/${REV}/`);
    await page.waitUntil('document.documentElement.dataset.entryReady === "true"');
    for (let i = 0; i < 3; i += 1) {
      await page.evaluate('document.getElementById("toggle").click()');
      await page.waitUntil('window.__press.snapshot().open === true && window.__press.snapshot().verifiedRev !== null');
      await page.evaluate('document.getElementById("toggle").click()');
      await page.waitUntil('window.__press.snapshot().open === false');
    }
    const all = page.allRequests();
    const blocks = page.blockRequests();
    assert.equal(blocks.length, 2);
    assert.equal(
      all.filter((r) => r.type === 'Script').length,
      1,
      '共享校验模块只应加载一次',
    );
    assert.ok(
      all.every((r) => new URL(r.url).origin === origin),
      '不得请求 localhost 之外的地址',
    );
  } finally {
    await page.close();
  }
});
