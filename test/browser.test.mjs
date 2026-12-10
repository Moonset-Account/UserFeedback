import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { once } from 'node:events';
import { createServer } from '../server.mjs';
import { launchChrome, connect, openPage } from '../tools/cdp.mjs';

const CANDIDATES = [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/Applications/Brave Browser.app/Contents/MacOS/Brave Browser',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
];

function findBrowser() {
  return CANDIDATES.find((p) => {
    try {
      fs.accessSync(p, fs.constants.X_OK);
      return true;
    } catch {
      return false;
    }
  }) || null;
}

const browser = findBrowser();
const skip = browser ? false : '本机未找到 Chrome/Chromium';

async function withPage(fn) {
  const server = createServer();
  await once(server.listen(0, '127.0.0.1'), 'listening');
  const port = server.address().port;
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'badge-browser-'));
  const chrome = launchChrome(browser, { profileDir: profile });
  let client;
  try {
    const wsUrl = await chrome.wsEndpoint;
    const browserWs = new URL(wsUrl);
    const versionRes = await fetch(`http://${browserWs.host}/json/version`);
    const { webSocketDebuggerUrl } = await versionRes.json();
    client = await connect(webSocketDebuggerUrl);
    await fn({ port, client, chrome });
  } finally {
    if (client) client.close();
    await chrome.close();
    server.close();
    fs.rmSync(profile, { recursive: true, force: true });
  }
}

test('真实浏览器（CDP）：自检页全部断言通过，且无控制台异常', { skip, timeout: 180000 }, async () => {
  await withPage(async ({ port, client }) => {
    const page = await openPage(client, `http://127.0.0.1:${port}/public/selftest.html`);
    const result = await page.waitFor('window.__selftest && window.__selftest.done', {
      timeout: 60000,
      label: '自检完成',
    }).then(() => page.evaluate('window.__selftest'));

    assert.ok(result.total >= 40, `断言数量偏少：${result.total}`);
    const failed = result.results.filter((r) => !r.ok);
    assert.equal(
      failed.length,
      0,
      `失败断言：\n${failed.map((r) => `- [${r.group}] ${r.label} :: ${r.why}`).join('\n')}`,
    );
    assert.equal(page.exceptions.length, 0, `页面未捕获异常：\n${page.exceptions.join('\n')}`);
  });
});

test('真实浏览器（CDP）：首页初始化、按钮交互与“旧签不回调”', { skip, timeout: 180000 }, async () => {
  await withPage(async ({ port, client }) => {
    const page = await openPage(client, `http://127.0.0.1:${port}/`);

    await page.waitFor('window.__badgeApp && window.__badgeApp.ready', { label: '应用初始化' });
    await page.waitFor("document.querySelectorAll('#badge-grid .chip').length === 17", { label: '17 枚活签渲染' });

    assert.equal(await page.evaluate("document.querySelectorAll('#badge-grid .chip').length"), 17);
    assert.equal(await page.evaluate("document.getElementById('live-count').textContent.trim()"), '17 枚活签');
    assert.equal(await page.evaluate("document.getElementById('round-pill').textContent.trim()"), '第 1 轮');

    // 点击真实按钮发放事件。
    await page.evaluate("document.getElementById('btn-revision').click()");
    await page.waitFor("document.getElementById('stat-answers').textContent.trim() === '17'", { label: '第一轮应答 17' });
    const firstEvent = await page.evaluate('window.__badgeApp.state.lastEventId');
    assert.equal(firstEvent, 'rev-1');

    // 重复投递同一事件。
    await page.evaluate("document.getElementById('btn-duplicate').click()");
    await new Promise((r) => setTimeout(r, 150));
    assert.equal(await page.evaluate("document.getElementById('stat-answers').textContent.trim()"), '17');
    assert.equal(await page.evaluate("window.__badgeApp.getHub().answers.filter(a => a.eventId === 'rev-1').length"), 17);

    // 关闭本批。
    await page.evaluate("document.getElementById('btn-close').click()");
    await page.waitFor("document.querySelectorAll('#badge-grid .chip').length === 0", { label: '活签清空' });
    assert.equal(await page.evaluate("document.querySelectorAll('#print-grid .chip').length"), 17);
    assert.equal(await page.evaluate("document.getElementById('stat-retired').textContent.trim()"), '17');

    // 换入第二轮。
    await page.evaluate("document.getElementById('btn-next').click()");
    await page.waitFor("document.querySelectorAll('#badge-grid .chip').length === 17", { label: '第二轮活签' });
    assert.equal(await page.evaluate("document.getElementById('round-pill').textContent.trim()"), '第 2 轮');

    await page.evaluate("document.getElementById('btn-revision').click()");
    await page.waitFor("document.getElementById('stat-answers').textContent.trim() === '34'", { label: '第二轮应答后 34' });

    const rounds = await page.evaluate(`(() => {
      const hub = window.__badgeApp.getHub();
      return {
        r1: hub.answers.filter(a => a.round === 1).length,
        r2: hub.answers.filter(a => a.round === 2).length,
        retiredWithAnswers: hub.retiredBadges.reduce((n, b) => n + b.answerLog.length, 0),
      };
    })()`);
    assert.deepEqual(rounds, { r1: 17, r2: 17, retiredWithAnswers: 17 });

    // 设备补送给 17 个旧引用，应答必须为 0。
    const beforeDelay = await page.evaluate('window.__badgeApp.getHub().answers.length');
    await page.evaluate("document.getElementById('btn-delayed').click()");
    const afterDelay = await page.evaluate('window.__badgeApp.getHub().answers.length');
    assert.equal(afterDelay, beforeDelay, '旧引用补送不得产生应答');
    const lastLog = await page.evaluate("document.querySelector('#log li').innerHTML");
    assert.match(lastLog, /应答 <b>0<\/b> 次/);

    // 再关闭再换第三轮，沿用约定。
    await page.evaluate("document.getElementById('btn-close').click()");
    await page.waitFor("document.querySelectorAll('#badge-grid .chip').length === 0", { label: '第三轮前清空' });
    await page.evaluate("document.getElementById('btn-next').click()");
    await page.waitFor("document.querySelectorAll('#badge-grid .chip').length === 17", { label: '第三轮活签' });
    assert.equal(await page.evaluate("document.querySelectorAll('#print-grid .chip').length"), 34);
    await page.evaluate("document.getElementById('btn-revision').click()");
    await page.waitFor("window.__badgeApp.getHub().answers.filter(a => a.round === 3).length === 17", { label: '第三轮应答' });

    const final = await page.evaluate(`(() => {
      const hub = window.__badgeApp.getHub();
      return {
        rounds: [1, 2, 3].map(r => hub.answers.filter(a => a.round === r).length),
        live: hub.liveCount,
        retired: hub.retiredCount,
        total: hub.answers.length,
        retiredAnswerLogs: hub.retiredBadges.reduce((n, b) => n + b.answerLog.length, 0),
        listenersLeft: hub.retiredBadges.filter(b => b.listenerAttached).length,
      };
    })()`);
    assert.deepEqual(final, {
      rounds: [17, 17, 17],
      live: 17,
      retired: 34,
      total: 51,
      retiredAnswerLogs: 34,
      listenersLeft: 0,
    });

    assert.equal(page.exceptions.length, 0, `页面未捕获异常：\n${page.exceptions.join('\n')}`);
    assert.equal(page.consoleErrors.length, 0, `控制台错误：\n${page.consoleErrors.join('\n')}`);
  });
});

test('真实浏览器（CDP）：重复投递与延迟补送不放大回调（性能）', { skip, timeout: 180000 }, async () => {
  await withPage(async ({ port, client }) => {
    const page = await openPage(client, `http://127.0.0.1:${port}/`);
    await page.waitFor('window.__badgeApp && window.__badgeApp.ready', { label: '应用初始化' });

    const perf = await page.evaluate(`(async () => {
      const { BadgeHub } = await import('/src/badge-hub.js');
      const hub = new BadgeHub();
      const N = 200, ROUNDS = 10;
      const t0 = performance.now();
      let responded = 0;
      for (let r = 1; r <= ROUNDS; r++) {
        hub.installBatch(Array.from({ length: N }, () => '打印窗校签'), { round: r });
        responded += hub.dispatchRevision({ eventId: 'evt-' + r }).responded;
        hub.closeBatch();
      }
      const cycleMs = performance.now() - t0;

      const dup = new BadgeHub();
      dup.installBatch(Array.from({ length: N }, () => '打印窗校签'), { round: 1 });
      const d0 = performance.now();
      for (let i = 0; i < 500; i++) dup.dispatchRevision({ eventId: 'same' });
      const dupMs = performance.now() - d0;
      return { responded, cycleMs, dupAnswers: dup.answers.length, dupMs, retired: hub.retiredCount };
    })()`);

    assert.equal(perf.responded, 2000);
    assert.equal(perf.retired, 2000);
    assert.equal(perf.dupAnswers, 200);
    assert.ok(perf.cycleMs < 2000, `规模化换签耗时 ${perf.cycleMs.toFixed(1)}ms`);
    assert.ok(perf.dupMs < 2000, `重复投递耗时 ${perf.dupMs.toFixed(1)}ms`);
  });
});
