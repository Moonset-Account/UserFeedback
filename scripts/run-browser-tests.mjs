// scripts/run-browser-tests.mjs
// ---------------------------------------------------------------------------
// Runs tests/verify.html in a real headless Chromium-family browser over the
// local HTTP origin, using the Chrome DevTools Protocol directly (Node's
// built-in WebSocket + fetch; no npm install, no Playwright/Puppeteer).
//
// It starts scripts/serve.mjs itself when VERIFY_BASE_URL is not reachable.
//
// Usage:
//   node scripts/run-browser-tests.mjs
//   VERIFY_BASE_URL=http://127.0.0.1:8123 node scripts/run-browser-tests.mjs
// ---------------------------------------------------------------------------

import { spawn } from 'node:child_process';
import { mkdtempSync, rmSync, existsSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

function parseBaseUrl() {
  const arg = process.argv.find((a) => a.startsWith('--base-url='));
  return process.env.VERIFY_BASE_URL || (arg ? arg.slice('--base-url='.length) : 'http://127.0.0.1:8123');
}
const BASE_URL = parseBaseUrl().replace(/\/$/, '');
const VERIFY_URL = `${BASE_URL}/tests/verify.html`;
const INDEX_URL = `${BASE_URL}/index.html`;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function waitForHttp(url, timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs;
  let lastError;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url, { method: 'GET' });
      if (response.ok) return true;
      lastError = new Error(`HTTP ${response.status}`);
    } catch (error) {
      lastError = error;
    }
    await sleep(300);
  }
  throw new Error(`waiting for ${url} failed: ${lastError?.message ?? 'timeout'}`);
}

function findChrome() {
  const candidates = [
    process.env.CHROME_BIN,
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/usr/bin/google-chrome',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
  ].filter(Boolean);
  for (const candidate of candidates) {
    if (candidate.includes('/') && existsSync(candidate)) return candidate;
    if (!candidate.includes('/')) return candidate; // PATH lookup
  }
  return null;
}

async function startServerIfNeeded() {
  try {
    const response = await fetch(INDEX_URL);
    if (response.ok) {
      console.log(`[runner] 使用已在运行的静态服务：${BASE_URL}`);
      return null;
    }
  } catch {
    // not reachable -> start our own
  }
  const port = new URL(BASE_URL).port || '80';
  const server = spawn(process.execPath, [path.join(ROOT, 'scripts', 'serve.mjs'), '--port', String(port), '--host', '127.0.0.1'], {
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  server.stdout.on('data', (chunk) => process.stdout.write(`[serve] ${chunk}`));
  server.stderr.on('data', (chunk) => process.stderr.write(`[serve] ${chunk}`));
  server.on('exit', (code) => {
    if (code !== 0 && code !== null) console.error(`[serve] exited with code ${code}`);
  });
  await waitForHttp(INDEX_URL);
  console.log(`[runner] 已启动本地静态服务：${BASE_URL}`);
  return server;
}

async function waitForDevToolsPort(profileDir, timeoutMs = 20000) {
  const portFile = path.join(profileDir, 'DevToolsActivePort');
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const { readFile } = await import('node:fs/promises');
      const content = await readFile(portFile, 'utf8');
      const port = Number(content.split('\n')[0].trim());
      if (port > 0) return port;
    } catch {
      // file not written yet
    }
    await sleep(200);
  }
  throw new Error('Chrome DevTools port file not appearing');
}

async function cdpFetchJson(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) throw new Error(`CDP HTTP ${response.status} for ${url}`);
  return response.json();
}

async function createPageTarget(port) {
  // Newer Chrome requires PUT for /json/new; try a small matrix.
  const attempts = [
    { method: 'PUT', url: `http://127.0.0.1:${port}/json/new?about:blank` },
    { method: 'GET', url: `http://127.0.0.1:${port}/json/new?about:blank` },
    { method: 'PUT', url: `http://127.0.0.1:${port}/json/new` },
    { method: 'GET', url: `http://127.0.0.1:${port}/json/new` },
  ];
  for (const attempt of attempts) {
    try {
      const target = await cdpFetchJson(attempt.url, { method: attempt.method });
      if (target && target.webSocketDebuggerUrl) return target;
    } catch {
      // try next
    }
  }
  const list = await cdpFetchJson(`http://127.0.0.1:${port}/json/list`);
  const page = list.find((target) => target.type === 'page' && target.webSocketDebuggerUrl);
  if (page) return page;
  throw new Error('无法创建/发现 CDP page target');
}

function connectCdp(wsUrl) {
  const ws = new WebSocket(wsUrl);
  let nextId = 0;
  const pending = new Map();
  const eventListeners = new Set();

  ws.addEventListener('message', (event) => {
    let message;
    try {
      message = JSON.parse(typeof event.data === 'string' ? event.data : event.data.toString());
    } catch {
      return;
    }
    if (message.id && pending.has(message.id)) {
      const { resolve, reject } = pending.get(message.id);
      pending.delete(message.id);
      if (message.error) reject(new Error(`CDP error ${message.id}: ${JSON.stringify(message.error)}`));
      else resolve(message.result);
      return;
    }
    if (message.method) {
      for (const listener of eventListeners) {
        try { listener(message); } catch { /* listener errors must not kill driver */ }
      }
    }
  });

  return new Promise((resolve, reject) => {
    ws.addEventListener('open', () => {
      resolve({
        send(method, params = {}) {
          const id = (nextId += 1);
          return new Promise((res, rej) => {
            pending.set(id, { resolve: res, reject: rej });
            ws.send(JSON.stringify({ id, method, params }));
          });
        },
        onEvent(listener) { eventListeners.add(listener); },
        close() { try { ws.close(); } catch { /* noop */ } },
      });
    }, { once: true });
    ws.addEventListener('error', () => reject(new Error('CDP WebSocket 连接失败')), { once: true });
  });
}

async function evaluateJson(cdp, expression) {
  const result = await cdp.send('Runtime.evaluate', {
    expression,
    returnByValue: true,
    awaitPromise: true,
  });
  if (result.exceptionDetails) {
    throw new Error(`Runtime.evaluate exception: ${JSON.stringify(result.exceptionDetails.exception?.description ?? result.exceptionDetails.text)}`);
  }
  return result.result?.value;
}

export async function runBrowserTests() {
  console.log('— 真实浏览器测试（Chrome + CDP）—');
  console.log(`  核验页: ${VERIFY_URL}`);

  const server = await startServerIfNeeded();
  const chromeBin = findChrome();
  if (!chromeBin) {
    throw new Error('未找到 Google Chrome / Chromium / Edge；请安装其一或设置 CHROME_BIN。也可手动用浏览器打开 tests/verify.html。');
  }
  console.log(`  浏览器: ${chromeBin}`);

  const profileDir = mkdtempSync(path.join(tmpdir(), 'card-verify-chrome-'));
  const chromeArgs = [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--window-size=1440,1000',
    '--remote-debugging-port=0',
    `--user-data-dir=${profileDir}`,
    'about:blank',
  ];
  const chrome = spawn(chromeBin, chromeArgs, { stdio: ['ignore', 'pipe', 'pipe'] });
  let chromeStderr = '';
  chrome.stderr.on('data', (chunk) => {
    chromeStderr += chunk.toString();
  });
  chrome.on('exit', (code) => {
    if (code !== 0 && code !== null) console.error(`[chrome] exited code ${code}\n${chromeStderr.slice(-1200)}`);
  });

  let cdp = null;
  let report = null;
  const consoleLines = [];
  const pageErrors = [];

  try {
    const port = await waitForDevToolsPort(profileDir);
    await waitForHttp(`http://127.0.0.1:${port}/json/version`, 15000).catch(() => {});
    // Give the DevTools HTTP endpoint a moment to settle.
    await sleep(400);
    const target = await createPageTarget(port);
    cdp = await connectCdp(target.webSocketDebuggerUrl);
    await cdp.send('Page.enable');
    await cdp.send('Runtime.enable');

    cdp.onEvent((message) => {
      if (message.method === 'Runtime.consoleAPICalled') {
        const args = message.params.args ?? [];
        const text = args.map((a) => a.value ?? a.description ?? a.type).join(' ');
        if (text) consoleLines.push(`[console.${message.params.type}] ${text}`);
      } else if (message.method === 'Runtime.exceptionThrown') {
        const details = message.params.exceptionDetails;
        pageErrors.push(details?.exception?.description || details?.text || 'page exception');
      }
    });

    await cdp.send('Page.navigate', { url: VERIFY_URL });

    const expression = `(() => {
      const report = window.__VERIFY_REPORT__;
      return report ? JSON.stringify(report) : null;
    })()`;

    const deadline = Date.now() + 90000;
    while (Date.now() < deadline) {
      await sleep(500);
      try {
        const raw = await evaluateJson(cdp, expression);
        if (raw) {
          report = JSON.parse(raw);
          break;
        }
      } catch (error) {
        // Evaluation may race with navigation; keep polling.
        consoleLines.push(`[driver] ${error.message}`);
      }
    }

    const shotPath = process.env.CARD_SHOT_PATH;
    if (shotPath && report) {
      // Optional visual QA: navigate the driven tab to the entry and capture it.
      await cdp.send('Page.navigate', { url: `${INDEX_URL}?count=30` });
      await sleep(1800);
      if (process.env.CARD_SHOT_EXPAND === '1') {
        await cdp.send('Runtime.evaluate', { expression: 'window.CardPage.expandAllInner()' });
        await sleep(1000);
      }
      const shot = await cdp.send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: Boolean(process.env.CARD_SHOT_FULL) });
      writeFileSync(shotPath, Buffer.from(shot.data, 'base64'));
      console.log(`[runner] 入口截图已保存: ${shotPath}`);
    }

    if (!report) {
      const title = await evaluateJson(cdp, 'document.title').catch(() => '(unknown)');
      throw new Error(`浏览器核验超时未产出报告（document.title=${title}）。页面错误：${pageErrors.join(' | ') || '无'}`);
    }
  } finally {
    if (cdp) cdp.close();
    try { chrome.kill('SIGTERM'); } catch { /* noop */ }
    setTimeout(() => {
      try { rmSync(profileDir, { recursive: true, force: true }); } catch { /* noop */ }
      if (server) {
        try { server.kill('SIGTERM'); } catch { /* noop */ }
      }
    }, 300);
  }

  for (const result of report.results ?? []) {
    const mark = result.pass ? 'PASS' : 'FAIL';
    console.log(`  ${mark}  ${result.name}  (${result.ms} ms)`);
    if (!result.pass && result.detail) {
      for (const line of String(result.detail).split('\n').slice(0, 6)) {
        console.log(`         ${line}`);
      }
    }
  }

  if (pageErrors.length > 0) {
    console.log('\n— 页面未捕获异常 —');
    for (const line of pageErrors.slice(0, 10)) console.log(`  ${line.split('\n')[0]}`);
  }
  if (consoleLines.length > 0) {
    console.log('\n— 浏览器控制台输出（最多 20 行）—');
    for (const line of consoleLines.slice(0, 20)) console.log(`  ${line.slice(0, 500)}`);
  }

  console.log(`\n汇总：${report.passed}/${report.total} 通过，${report.failed} 失败${report.fatal ? `；致命：${report.fatal}` : ''}`);
  console.log(`浏览器：${report.userAgent ?? ''}`);

  if (report.ok) {
    console.log('RESULT: BROWSER_PASS');
  } else {
    console.log('RESULT: BROWSER_FAIL');
  }
  return { ok: Boolean(report.ok), report };
}

const invokedDirectly = process.argv[1]
  && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href;

if (invokedDirectly) {
  runBrowserTests()
    .then(({ ok }) => process.exit(ok ? 0 : 1))
    .catch((error) => {
      console.error(`[runner] 浏览器测试驱动失败：${error?.stack ?? error}`);
      console.log('提示：也可在本地静态服务下用浏览器直接打开 http://127.0.0.1:8123/tests/verify.html');
      process.exit(2);
    });
}
