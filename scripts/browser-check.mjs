#!/usr/bin/env node
// 可选的真机浏览器核验（零 npm 依赖，使用 Node 24 内置 WebSocket 走 CDP）。
//   node scripts/browser-check.mjs
// 自动发现本机 Google Chrome / Chromium / Edge，启动无头实例，
// 依次打开公开预览与内部诊断页，读取 window.__PUBLIC_SELFTEST__ /
// window.__DIAGNOSTIC_SELFTEST__ 并断言全部通过。
// 找不到浏览器时打印 SKIP 并以 0 退出（不把“无浏览器”当作实现失败）。

import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createServer } from '../server.mjs';

const CHROME_CANDIDATES = [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
  '/opt/homebrew/bin/chromium',
  '/opt/homebrew/bin/google-chrome',
];

function findBrowser() {
  for (const p of CHROME_CANDIDATES) if (fs.existsSync(p)) return p;
  const pathDirs = (process.env.PATH || '').split(path.delimiter);
  for (const dir of pathDirs) {
    for (const name of ['google-chrome', 'chromium', 'chromium-browser', 'microsoft-edge']) {
      const p = path.join(dir, name);
      try { if (fs.statSync(p).isFile()) return p; } catch { /* ignore */ }
    }
  }
  return null;
}

function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

async function cdpConnect(wsUrl) {
  const ws = new WebSocket(wsUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener('open', resolve, { once: true });
    ws.addEventListener('error', reject, { once: true });
  });
  let id = 0;
  const pending = new Map();
  ws.addEventListener('message', (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) reject(new Error(JSON.stringify(msg.error)));
      else resolve(msg.result);
    }
  });
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const mid = ++id;
    pending.set(mid, { resolve, reject });
    ws.send(JSON.stringify({ id: mid, method, params }));
  });
  return { ws, send, close: () => ws.close() };
}

async function evaluateJson(cdp, expression) {
  const r = await cdp.send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) throw new Error(JSON.stringify(r.exceptionDetails.exception?.description ?? r.exceptionDetails));
  return r.result.value ? JSON.parse(r.result.value) : null;
}

async function waitForSelfTest(cdp, globalName, timeoutMs = 25000) {
  const deadline = Date.now() + timeoutMs;
  let last = null;
  while (Date.now() < deadline) {
    last = await evaluateJson(cdp, `window.${globalName} ? JSON.stringify(window.${globalName}) : null`).catch(() => null);
    if (last && last.ok === true) return last;
    if (last && last.ok === false) return last; // 已出失败结果也返回
    await sleep(500);
  }
  return { ok: false, timeout: true, last };
}

export async function runBrowserCheck() {
  const browser = findBrowser();
  if (!browser) {
    console.log('SKIP: 未发现本机 Chrome/Chromium/Edge；请用浏览器打开 http://127.0.0.1:8123/web/index.html 查看页内自检。');
    return { ran: false };
  }
  console.log(`使用浏览器：${browser}`);

  const tmpProfile = fs.mkdtempSync(path.join(os.tmpdir(), 'thumb-cdp-'));
  const server = createServer({ captureFile: path.join(tmpProfile, 'captured.jsonl'), log: () => {} });
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  const base = `http://127.0.0.1:${server.address().port}`;
  const pubUrl = `${base}/web/index.html`;
  const diagUrl = `${base}/internal/diagnostic.html`;

  const chrome = spawn(browser, [
    '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
    '--disable-extensions', '--disable-background-networking',
    `--remote-debugging-port=0`, `--user-data-dir=${tmpProfile}`, pubUrl,
  ], { stdio: ['ignore', 'pipe', 'pipe'] });
  let chromeErr = '';
  chrome.stderr.on('data', (d) => { chromeErr += d.toString(); });

  let cdp = null;
  try {
    // 等待 DevToolsActivePort。
    const portFile = path.join(tmpProfile, 'DevToolsActivePort');
    let cdpPort = null;
    for (let i = 0; i < 60; i += 1) {
      try {
        const txt = fs.readFileSync(portFile, 'utf8');
        cdpPort = Number(txt.split('\n')[0]);
        if (cdpPort) break;
      } catch { /* wait */ }
      await sleep(250);
    }
    if (!cdpPort) throw new Error(`Chrome DevTools 端口未就绪。stderr: ${chromeErr.slice(-500)}`);

    let targets = [];
    for (let i = 0; i < 40; i += 1) {
      targets = await (await fetch(`http://127.0.0.1:${cdpPort}/json/list`)).json().catch(() => []);
      const page = targets.find((t) => t.type === 'page' && t.webSocketDebuggerUrl);
      if (page) {
        cdp = await cdpConnect(page.webSocketDebuggerUrl);
        await cdp.send('Runtime.enable');
        await cdp.send('Page.enable');
        break;
      }
      await sleep(250);
    }
    if (!cdp) throw new Error('未找到可调试页面目标');

    console.log('等待公开页场景自检（冷开 A→B，约 4–6 秒）…');
    const pub = await waitForSelfTest(cdp, '__PUBLIC_SELFTEST__');
    console.log(`公开页自检 ok=${pub.ok}`);
    for (const c of pub.checks ?? []) console.log(`  ${c.pass ? '✅' : '❌'} ${c.label}`);
    if (pub.requests) console.log(`  观测请求 ${pub.requestCount} 个；私有命中 ${pub.checks.find((c) => c.id === 'no-private-requests')?.detail?.length ?? 0}`);

    await cdp.send('Page.navigate', { url: diagUrl });
    console.log('等待内部诊断页自检…');
    const diag = await waitForSelfTest(cdp, '__DIAGNOSTIC_SELFTEST__');
    console.log(`诊断页自检 ok=${diag.ok}`);
    for (const c of diag.checks ?? []) console.log(`  ${c.pass ? '✅' : '❌'} ${c.label}`);

    const allOk = pub.ok === true && diag.ok === true;
    console.log(allOk ? '\nBROWSER-CHECK: ALL BROWSER ASSERTIONS PASSED' : '\nBROWSER-CHECK: FAILURES PRESENT');
    if (!allOk) process.exitCode = 1;
    return { ran: true, ok: allOk, browser, pub, diag };
  } catch (err) {
    console.error('BROWSER-CHECK ERROR:', err.message);
    process.exitCode = 1;
    return { ran: true, ok: false, browser, error: String(err?.stack ?? err) };
  } finally {
    cdp?.close();
    chrome.kill('SIGTERM');
    await new Promise((r) => server.close(r));
    setTimeout(() => fs.rmSync(tmpProfile, { recursive: true, force: true }), 500);
  }
}

const invokedDirectly = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (invokedDirectly) {
  runBrowserCheck();
}
