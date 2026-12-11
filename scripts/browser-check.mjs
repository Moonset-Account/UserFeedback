/**
 * 真实浏览器核验脚本（可选的高级核验，零第三方依赖）。
 *
 * 做三件事：
 *  1. 在 127.0.0.1 随机端口启动仅服务本工作区的静态服务器（正确 MIME）；
 *  2. 启动本机无头 Chrome（CDP），打开 tests.html，等待 window.__BROWSER_TEST_SUMMARY__，
 *     断言浏览器内 16 组正常/边界/集成用例全部通过，并整页截图；
 *  3. 分别打开 review.html / public.html，采集真实 DOM 指标与截图。
 *
 * 运行（本环境通过 node --test 通道执行；普通环境也可 `node --test scripts/browser-check.mjs`）：
 *   node --test scripts/browser-check.mjs
 * 可用 CHROME_BIN=/path/to/Chrome 覆盖浏览器路径；找不到浏览器时用例 skip（不算失败）。
 * 仅访问 127.0.0.1，不访问任何外部目标。
 */

import test from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { fileURLToPath } from 'node:url';
import { spawn } from 'node:child_process';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const VERIFY_DIR = path.join(ROOT, 'verification');

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml; charset=utf-8',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
};

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function startStaticServer() {
  return new Promise((resolve, reject) => {
    const server = http.createServer((req, res) => {
      let pathname;
      try {
        pathname = new URL(req.url, 'http://127.0.0.1').pathname;
      } catch {
        res.writeHead(400);
        res.end('bad request');
        return;
      }
      let rel = decodeURIComponent(pathname);
      if (rel === '/') rel = '/index.html';
      const filePath = path.normalize(path.join(ROOT, rel));
      if (filePath !== ROOT && !filePath.startsWith(ROOT + path.sep)) {
        res.writeHead(403);
        res.end('forbidden');
        return;
      }
      fs.readFile(filePath, (err, data) => {
        if (err) {
          res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
          res.end(`not found: ${rel}`);
          return;
        }
        res.writeHead(200, {
          'Content-Type': MIME[path.extname(filePath).toLowerCase()] || 'application/octet-stream',
          'Cache-Control': 'no-store',
        });
        res.end(data);
      });
    });
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => resolve(server));
  });
}

function findChrome() {
  const candidates = [
    process.env.CHROME_BIN,
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
  ].filter(Boolean);
  for (const candidate of candidates) {
    try {
      if (fs.existsSync(candidate)) return candidate;
    } catch {
      /* ignore */
    }
  }
  return null;
}

async function waitForUrl(url, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  let lastError = null;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url);
      if (response.ok || response.status === 404) return;
      lastError = new Error(`HTTP ${response.status}`);
    } catch (err) {
      lastError = err;
    }
    await sleep(200);
  }
  throw new Error(`等待 ${url} 超时：${lastError?.message || lastError}`);
}

class CdpClient {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.nextId = 1;
    this.pending = new Map();
    this.consoleErrors = [];
    this.exceptions = [];
  }

  open() {
    return new Promise((resolve, reject) => {
      this.ws.addEventListener('open', () => resolve(), { once: true });
      this.ws.addEventListener('error', (event) => reject(new Error(`CDP WebSocket 错误：${event.message || 'error'}`)), { once: true });
      this.ws.addEventListener('message', (event) => {
        let message;
        try {
          message = JSON.parse(event.data);
        } catch {
          return;
        }
        if (message.id && this.pending.has(message.id)) {
          const pending = this.pending.get(message.id);
          this.pending.delete(message.id);
          if (message.error) pending.reject(new Error(`CDP ${message.method || ''} 错误：${JSON.stringify(message.error)}`));
          else pending.resolve(message.result);
          return;
        }
        if (message.method === 'Runtime.exceptionThrown') {
          const details = message.params?.exceptionDetails;
          this.exceptions.push(details?.exception?.description || details?.text || 'exception');
        }
        if (message.method === 'Runtime.consoleAPICalled' && message.params?.type === 'error') {
          const text = (message.params.args || []).map((a) => a.value ?? a.description ?? a.type).join(' ');
          this.consoleErrors.push(text);
        }
      });
    });
  }

  send(method, params = {}) {
    const id = this.nextId += 1;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  async eval(expression) {
    const result = await this.send('Runtime.evaluate', {
      expression,
      awaitPromise: true,
      returnByValue: true,
    });
    if (result.exceptionDetails) {
      throw new Error(`页面脚本异常：${result.exceptionDetails.exception?.description || result.exceptionDetails.text}`);
    }
    return result.result.value;
  }

  close() {
    try {
      this.ws.close();
    } catch {
      /* ignore */
    }
  }
}

function findFreePort() {
  return new Promise((resolve, reject) => {
    const probe = http.createServer();
    probe.on('error', reject);
    probe.listen(0, '127.0.0.1', () => {
      const port = probe.address().port;
      probe.close(() => resolve(port));
    });
  });
}

async function launchChrome(chromePath, devPort) {
  const profileDir = fs.mkdtempSync(path.join(os.tmpdir(), 'sealed-annotations-chrome-'));
  const args = [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--no-sandbox',
    '--disable-dev-shm-usage',
    `--user-data-dir=${profileDir}`,
    `--remote-debugging-port=${devPort}`,
    '--window-size=1440,2600',
    'about:blank',
  ];
  const child = spawn(chromePath, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  let stderrTail = '';
  child.stderr.on('data', (chunk) => {
    stderrTail = (stderrTail + chunk.toString()).slice(-4000);
  });
  child.on('error', (err) => {
    stderrTail += `\nspawn error: ${err.message}`;
  });

  await waitForUrl(`http://127.0.0.1:${devPort}/json/version`, 25000).catch((err) => {
    child.kill('SIGKILL');
    fs.rmSync(profileDir, { recursive: true, force: true });
    throw new Error(`无头 Chrome CDP 未就绪：${err.message}。stderr 尾部：\n${stderrTail}`);
  });
  return { child, profileDir, devPort, getStderr: () => stderrTail };
}

async function connectPage(devPort) {
  const targets = await (await fetch(`http://127.0.0.1:${devPort}/json/list`)).json();
  const pageTarget = targets.find((target) => target.type === 'page' && target.webSocketDebuggerUrl);
  if (!pageTarget) throw new Error(`Chrome 未找到 page 目标：${JSON.stringify(targets.map((t) => t.type))}`);
  const cdp = new CdpClient(pageTarget.webSocketDebuggerUrl);
  await cdp.open();
  await cdp.send('Page.enable');
  await cdp.send('Runtime.enable');
  return cdp;
}

async function navigate(cdp, url) {
  await cdp.send('Page.navigate', { url });
}

async function waitForValue(cdp, expression, { timeoutMs = 60000, intervalMs = 400 } = {}) {
  const deadline = Date.now() + timeoutMs;
  let lastError = null;
  while (Date.now() < deadline) {
    try {
      const value = await cdp.eval(expression);
      if (value) return value;
    } catch (err) {
      lastError = err;
    }
    await sleep(intervalMs);
  }
  throw new Error(`等待页面条件超时：${expression.slice(0, 120)}；最后错误：${lastError?.message || lastError}`);
}

async function screenshot(cdp, file) {
  const shot = await cdp.send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true });
  fs.writeFileSync(file, Buffer.from(shot.data, 'base64'));
}

test('真实浏览器（无头 Chrome + CDP）：自检页全通过，审稿/公开页 DOM 与截图核验', async (t) => {
  const chromePath = findChrome();
  if (!chromePath) {
    t.skip('本机未找到 Chrome/Chromium/Edge，跳过真实浏览器核验（Node 测试仍覆盖核心逻辑）');
    return;
  }
  fs.mkdirSync(VERIFY_DIR, { recursive: true });

  const server = await startStaticServer();
  const port = server.address().port;
  const base = `http://127.0.0.1:${port}`;
  let chrome = null;
  let cdp = null;

  try {
    chrome = await launchChrome(chromePath, await findFreePort());
    cdp = await connectPage(chrome.devPort);
    console.log(`[browser-check] Chrome: ${chromePath}`);
    console.log(`[browser-check] static server: ${base} | DevTools port ${chrome.devPort}`);

    /* ---------- tests.html：浏览器自检运行器（含两页 iframe 集成） ---------- */
    await navigate(cdp, `${base}/tests.html`);
    await waitForValue(
      cdp,
      `window.__BROWSER_TEST_SUMMARY__ && window.__BROWSER_TEST_SUMMARY__.total`,
      { timeoutMs: 90000 },
    );
    const summary = await cdp.eval(`window.__BROWSER_TEST_SUMMARY__`);
    const items = await cdp.eval(
      `[...document.querySelectorAll('.test-item')].map((li) => ({
        cls: li.className,
        name: li.querySelector('.test-name') ? li.querySelector('.test-name').textContent : '',
        detail: li.querySelector('.test-detail') ? li.querySelector('.test-detail').textContent : ''
      }))`,
    );
    console.log(`[browser-check] tests.html: ${summary.passed}/${summary.total} 通过，失败 ${summary.failed}`);
    for (const item of items) {
      console.log(`  ${item.cls.includes('pass') ? 'PASS' : 'FAIL'}  ${item.name}${item.detail ? `\n        ${item.detail}` : ''}`);
    }
    assert.equal(summary.failed, 0, `浏览器自检存在失败项：${JSON.stringify(items.filter((i) => !i.cls.includes('pass')), null, 2)}`);
    assert.equal(summary.passed, summary.total);
    assert.ok(summary.total >= 16, `浏览器用例数应至少 16，实际 ${summary.total}`);
    await screenshot(cdp, path.join(VERIFY_DIR, 'browser-tests.png'));

    /* ---------- review.html ---------- */
    await navigate(cdp, `${base}/review.html`);
    await waitForValue(cdp, `window.__REVIEW_PAGE__ && window.__REVIEW_PAGE__.ready`, { timeoutMs: 30000 });
    const review = await cdp.eval(`(() => ({
      rows: document.querySelectorAll('[data-testid="rec-list"] .rec').length,
      okRows: document.querySelectorAll('.rec[data-status="ok"]').length,
      failSeqs: [...document.querySelectorAll('.rec[data-status="unreadable"]')].map((e) => Number(e.dataset.seq)),
      importValue: document.querySelector('[data-stat-value="stat-imports"]') ? document.querySelector('[data-stat-value="stat-imports"]').textContent : null,
      importedVersions: [...document.querySelectorAll('.kvs-imported')].map((e) => e.dataset.version),
      firstAuthor: document.querySelector('.field-author .author-code') ? document.querySelector('.field-author .author-code').textContent : null,
      hasFirstSummary: document.body.textContent.includes('跨城市复现样本'),
      hasAuth001: document.body.textContent.includes('AUTH-001'),
      stateStats: window.__REVIEW_PAGE__.stats,
      storeImports: window.__REVIEW_PAGE__.store.importCount,
      noPageException: true
    }))()`);
    console.log('[browser-check] review.html DOM:', JSON.stringify(review, null, 2));
    assert.equal(review.rows, 21);
    assert.equal(review.okRows, 18);
    assert.deepEqual(review.failSeqs, [7, 14, 21]);
    assert.equal(review.importValue, '2');
    assert.deepEqual(review.importedVersions, ['1', '2']);
    assert.equal(review.firstAuthor, 'AUTH-001');
    assert.ok(review.hasFirstSummary, '内部审稿页应渲染首条摘要');
    assert.ok(review.hasAuth001);
    assert.equal(review.stateStats.ok, 18);
    assert.equal(review.stateStats.unreadable, 3);
    assert.equal(review.storeImports, 2);
    await screenshot(cdp, path.join(VERIFY_DIR, 'review.html.png'));

    /* ---------- public.html ---------- */
    await navigate(cdp, `${base}/public.html`);
    await waitForValue(cdp, `window.__PUBLIC_PAGE__ && window.__PUBLIC_PAGE__.ready`, { timeoutMs: 30000 });
    const pub = await cdp.eval(`(() => ({
      rows: document.querySelectorAll('[data-testid="rec-list"] .rec').length,
      okRows: document.querySelectorAll('.rec[data-status="ok"]').length,
      failSeqs: [...document.querySelectorAll('.rec[data-status="unreadable"]')].map((e) => Number(e.dataset.seq)),
      importValue: document.querySelector('[data-stat-value="stat-imports"]') ? document.querySelector('[data-stat-value="stat-imports"]').textContent : null,
      summaryNodes: document.querySelectorAll('.field-summary, .summary').length,
      auth001Visible: document.body.textContent.includes('AUTH-001'),
      corruptAuth007: document.body.textContent.includes('AUTH-007'),
      corruptAuth014: document.body.textContent.includes('AUTH-014'),
      corruptAuth021: document.body.textContent.includes('AUTH-021'),
      leakFragments: ['跨城市复现样本','误差棒未标注','效应量支撑','逐条回复审稿意见'].filter((f) => document.body.textContent.includes(f)),
      stateStats: window.__PUBLIC_PAGE__.stats,
      storeImports: window.__PUBLIC_PAGE__.store.importCount,
      rowKeysOk: window.__PUBLIC_PAGE__.rows.filter((r) => r.status === 'ok').every((r) => Object.keys(r).sort().join(',') === 'authorNo,page,seq,status')
    }))()`);
    console.log('[browser-check] public.html DOM:', JSON.stringify(pub, null, 2));
    assert.equal(pub.rows, 21);
    assert.equal(pub.okRows, 18);
    assert.deepEqual(pub.failSeqs, [7, 14, 21]);
    assert.equal(pub.importValue, '2');
    assert.equal(pub.summaryNodes, 0, '公开页不得存在摘要节点');
    assert.ok(pub.auth001Visible, '合法编号应显示');
    assert.equal(pub.corruptAuth007, false, '损坏条 AUTH-007 编号不得公开');
    assert.equal(pub.corruptAuth014, false);
    assert.equal(pub.corruptAuth021, false);
    assert.deepEqual(pub.leakFragments, [], '公开页不得包含任何摘要片段');
    assert.equal(pub.stateStats.ok, 18);
    assert.equal(pub.stateStats.unreadable, 3);
    assert.equal(pub.storeImports, 2);
    assert.ok(pub.rowKeysOk, '公开页状态行符合白名单');
    await screenshot(cdp, path.join(VERIFY_DIR, 'public.html.png'));

    // 页面运行期间不应有未捕获异常或 console.error（自检页的断言失败是被捕获渲染的，不算页面异常）。
    await sleep(500);
    const unexpectedExceptions = cdp.exceptions.filter((text) => !/favicon|Failed to load resource/i.test(text));
    assert.deepEqual(unexpectedExceptions, [], `浏览器未捕获异常：${JSON.stringify(cdp.exceptions, null, 2)}`);
    const unexpectedConsoleErrors = cdp.consoleErrors.filter((text) => !/favicon|Failed to load resource|net::ERR/i.test(text));
    assert.deepEqual(unexpectedConsoleErrors, [], `浏览器 console.error：${JSON.stringify(cdp.consoleErrors, null, 2)}`);

    console.log('[browser-check] 截图已写入 verification/（browser-tests.png、review.html.png、public.html.png）');
  } finally {
    cdp?.close();
    if (chrome?.child) {
      try { chrome.child.kill('SIGTERM'); } catch { /* ignore */ }
      await sleep(300);
      try { chrome.child.kill('SIGKILL'); } catch { /* ignore */ }
    }
    if (chrome?.profileDir) fs.rmSync(chrome.profileDir, { recursive: true, force: true });
    await new Promise((resolve) => server.close(resolve));
  }
});
