// scripts/browser-runner.mjs
// 零第三方依赖的浏览器测试运行器：
//   1. 在 workspace 根目录启动仅绑定 127.0.0.1 的静态文件服务器；
//   2. 启动本机 Google Chrome / Chromium（headless，独立临时 profile）；
//   3. 通过 Chrome DevTools Protocol（Node 24 内置 WebSocket/fetch）打开
//      tests/browser.test.html，读取 window.__BROWSER_TEST_RESULT__；
//   4. 保存测试页与 index.html 入口截图到 test-results/。
// 只访问 localhost，不联网、不安装任何依赖。
//
// 可被 scripts/run-browser-tests.mjs（CLI）或 tests/browser-cdp.test.js（node:test）复用。

import http from 'node:http';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.ico': 'image/x-icon',
  '.map': 'application/json; charset=utf-8',
};

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export function findChrome() {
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
  return candidates.find((p) => {
    try { return fs.existsSync(p); } catch { return false; }
  }) || null;
}

export function startStaticServer(root = ROOT) {
  const server = http.createServer((req, res) => {
    try {
      const url = new URL(req.url, 'http://127.0.0.1');
      let pathname = decodeURIComponent(url.pathname);
      if (pathname === '/') pathname = '/index.html';
      const filePath = path.normalize(path.join(root, pathname));
      if (!filePath.startsWith(root + path.sep) && filePath !== root) {
        res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('403 Forbidden');
        return;
      }
      fs.readFile(filePath, (err, data) => {
        if (err) {
          res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
          res.end(`404 Not Found: ${pathname}`);
          return;
        }
        res.writeHead(200, {
          'Content-Type': MIME[path.extname(filePath).toLowerCase()] || 'application/octet-stream',
          'Cache-Control': 'no-store',
        });
        res.end(data);
      });
    } catch (err) {
      res.writeHead(500);
      res.end(String(err));
    }
  });
  return new Promise((resolve, reject) => {
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => resolve(server));
  });
}

async function fetchJson(url, timeoutMs = 5000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(url, { signal: controller.signal });
    if (!res.ok) throw new Error(`HTTP ${res.status} for ${url}`);
    return await res.json();
  } finally {
    clearTimeout(timer);
  }
}

export class CdpClient {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.nextId = 1;
    this.pending = new Map();
    this.eventListeners = [];
    this.messageLog = [];
  }

  ready() {
    if (this.ws.readyState === WebSocket.OPEN) return Promise.resolve();
    return new Promise((resolve, reject) => {
      this.ws.addEventListener('open', () => resolve(), { once: true });
      this.ws.addEventListener('error', (e) => reject(new Error('CDP WebSocket 错误：' + (e.message || 'unknown'))), { once: true });
    });
  }

  connect() {
    this.ws.addEventListener('message', (ev) => {
      let msg;
      try { msg = JSON.parse(typeof ev.data === 'string' ? ev.data : Buffer.from(ev.data).toString()); }
      catch { return; }
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(`CDP ${msg.method || ''} 错误: ${msg.error.message}`));
        else resolve(msg.result);
        return;
      }
      if (msg.method) {
        for (const listener of this.eventListeners.slice()) {
          try { listener(msg); } catch { /* 监听器异常不影响主流程 */ }
        }
      }
    });
    return this.ready();
  }

  send(method, params = {}, sessionId) {
    const id = this.nextId += 1;
    const payload = { id, method, params };
    if (sessionId) payload.sessionId = sessionId;
    const promise = new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
    });
    this.ws.send(JSON.stringify(payload));
    return promise;
  }

  onEvent(listener) { this.eventListeners.push(listener); }

  close() {
    try { this.ws.close(); } catch { /* noop */ }
  }
}

async function waitForDevToolsPort(profileDir, chromeProc, logLines) {
  const portFile = path.join(profileDir, 'DevToolsActivePort');
  for (let i = 0; i < 150; i += 1) {
    if (chromeProc.exitCode !== null) {
      throw new Error(`Chrome 提前退出（code=${chromeProc.exitCode}）。日志：\n${logLines.join('\n')}`);
    }
    try {
      if (fs.existsSync(portFile)) {
        const txt = fs.readFileSync(portFile, 'utf8').trim().split('\n');
        const port = Number(txt[0]);
        if (port > 0) return port;
      }
    } catch { /* 轮询 */ }
    await sleep(100);
  }
  throw new Error(`等待 Chrome DevTools 端口超时。日志：\n${logLines.join('\n')}`);
}

export async function runBrowserTests(options = {}) {
  const root = options.root || ROOT;
  const outDir = options.outDir || path.join(root, 'test-results');
  fs.mkdirSync(outDir, { recursive: true });

  const chromeBin = options.chromeBin || findChrome();
  if (!chromeBin) {
    throw new Error('未找到 Chrome/Chromium，请设置环境变量 CHROME_BIN 指向可执行文件。');
  }

  const server = await startStaticServer(root);
  const port = server.address().port;
  const baseUrl = `http://127.0.0.1:${port}`;

  const profileDir = options.profileDir || fs.mkdtempSync(path.join(os.tmpdir(), 'ga-gauge-chrome-'));
  const logLines = [];
  const chromeArgs = [
    '--headless=new',
    '--no-sandbox',
    '--disable-gpu',
    '--disable-dev-shm-usage',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--remote-debugging-port=0',
    `--user-data-dir=${profileDir}`,
    '--window-size=1280,1000',
    'about:blank',
  ];
  const chromeProc = spawn(chromeBin, chromeArgs, {
    stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, HOME: process.env.HOME || os.tmpdir() },
  });
  chromeProc.stdout.on('data', (d) => logLines.push(`[chrome stdout] ${d.toString().trim()}`));
  chromeProc.stderr.on('data', (d) => {
    const line = d.toString().trim();
    if (line) logLines.push(`[chrome stderr] ${line}`);
  });

  let cdp = null;
  let result = null;
  const browserLogs = [];
  const artifacts = {};

  try {
    const debugPort = await waitForDevToolsPort(profileDir, chromeProc, logLines);
    const versionInfo = await fetchJson(`http://127.0.0.1:${debugPort}/json/version`);
    const chromeVersion = versionInfo.Browser;

    cdp = new CdpClient(versionInfo.webSocketDebuggerUrl);
    await cdp.connect();

    const { targetId } = await cdp.send('Target.createTarget', { url: 'about:blank' });
    const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true });
    await cdp.send('Page.enable', {}, sessionId);
    await cdp.send('Runtime.enable', {}, sessionId);
    await cdp.send('Log.enable', {}, sessionId);
    await cdp.send('Emulation.setDeviceMetricsOverride', {
      width: 1280, height: 1000, deviceScaleFactor: 1, mobile: false,
    }, sessionId);

    cdp.onEvent((msg) => {
      if (msg.sessionId !== sessionId) return;
      if (msg.method === 'Runtime.consoleAPICalled') {
        const text = (msg.params.args || [])
          .map((a) => (a.value !== undefined ? a.value : a.description || a.type || ''))
          .join(' ');
        browserLogs.push(`[console.${msg.params.type}] ${text}`);
      } else if (msg.method === 'Runtime.exceptionThrown') {
        const details = msg.params.exceptionDetails || {};
        browserLogs.push(`[page exception] ${details.exception?.description || details.text || 'unknown'}`);
      } else if (msg.method === 'Log.entryAdded') {
        const e = msg.params.entry || {};
        browserLogs.push(`[browser-log.${e.level}] ${e.source}: ${e.text}`);
      }
    });

    const testUrl = `${baseUrl}/tests/browser.test.html`;
    await cdp.send('Page.navigate', { url: testUrl }, sessionId);

    const deadline = Date.now() + (options.timeoutMs || 120000);
    while (Date.now() < deadline) {
      await sleep(500);
      const evalRes = await cdp.send('Runtime.evaluate', {
        expression: 'window.__BROWSER_TEST_RESULT__',
        returnByValue: true,
      }, sessionId);
      const value = evalRes?.result?.value;
      if (value && value.done) { result = value; break; }
    }
    if (!result) {
      throw new Error(`浏览器测试在 ${options.timeoutMs || 120000}ms 内未完成。页面日志：\n${browserLogs.join('\n')}\nChrome 日志：\n${logLines.slice(-20).join('\n')}`);
    }

    // 测试页全页截图
    try {
      const shot = await cdp.send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true }, sessionId);
      artifacts.testPageShot = path.join(outDir, 'browser-test.png');
      fs.writeFileSync(artifacts.testPageShot, Buffer.from(shot.data, 'base64'));
    } catch (err) { browserLogs.push(`[screenshot test page failed] ${err.message}`); }

    // 导航到真实入口 index.html，等待自动分块绘制后截图并读取状态
    try {
      await cdp.send('Page.navigate', { url: `${baseUrl}/index.html` }, sessionId);
      await sleep(2800);
      const stateEval = await cdp.send('Runtime.evaluate', {
        expression: `JSON.stringify({
          title: document.title,
          markDots: document.querySelectorAll('.ga-mark-dot').length,
          markGroups: document.querySelectorAll('.ga-mark').length,
          phase: document.getElementById('ga-phase')?.textContent || null,
          longBadge: document.getElementById('ga-stat-long')?.textContent || null,
          longMax: document.getElementById('ga-stat-long-max')?.textContent || null,
          chunks: document.getElementById('ga-stat-chunks')?.textContent || null,
          acceptance: document.getElementById('ga-acceptance')?.textContent || null,
          gaApp: !!window.GaugeApp
        })`,
        returnByValue: true,
      }, sessionId);
      artifacts.indexState = JSON.parse(stateEval?.result?.value || '{}');
      const shot2 = await cdp.send('Page.captureScreenshot', { format: 'png' }, sessionId);
      artifacts.indexShot = path.join(outDir, 'index.png');
      fs.writeFileSync(artifacts.indexShot, Buffer.from(shot2.data, 'base64'));
    } catch (err) {
      browserLogs.push(`[index shot/state failed] ${err.message}`);
    }

    try { await cdp.send('Target.closeTarget', { targetId }); } catch { /* noop */ }

    return {
      ok: result.ok === true,
      result,
      chromeVersion,
      baseUrl,
      artifacts,
      browserLogs,
      chromeLogs: logLines.slice(-30),
    };
  } finally {
    if (cdp) cdp.close();
    try { chromeProc.kill('SIGTERM'); } catch { /* noop */ }
    await sleep(300);
    if (!chromeProc.killed) {
      try { chromeProc.kill('SIGKILL'); } catch { /* noop */ }
    }
    await new Promise((resolve) => {
      if (server.listening) server.close(resolve);
      else resolve();
    });
    if (!options.keepProfile) {
      try { fs.rmSync(profileDir, { recursive: true, force: true }); } catch { /* noop */ }
    }
  }
}

export function formatReport(run) {
  const r = run.result;
  const lines = [];
  lines.push('================ 浏览器测试报告（真实 Chrome / CDP） ================');
  lines.push(`Chrome: ${run.chromeVersion || 'unknown'}`);
  lines.push(`测试页: ${run.baseUrl}/tests/browser.test.html`);
  lines.push(`结果: ${r.ok ? 'PASS' : 'FAIL'}（${r.cases.length} 项断言）`);
  lines.push('');
  for (const c of r.cases) {
    lines.push(`${c.ok ? 'PASS' : 'FAIL'}  ${c.name}`);
    if (c.detail) lines.push(`       ${c.detail.replace(/\n/g, '\n       ')}`);
    if (c.error) lines.push(`       ERROR: ${c.error.split('\n').slice(0, 4).join('\n       ')}`);
  }
  lines.push('');
  lines.push('---------------- 性能数据 ----------------');
  lines.push(JSON.stringify(r.perf, null, 2));
  if (run.browserLogs.length) {
    lines.push('');
    lines.push('---------------- 浏览器控制台 ----------------');
    lines.push(run.browserLogs.join('\n'));
  }
  if (run.artifacts.testPageShot) lines.push(`\n截图: ${run.artifacts.testPageShot}`);
  if (run.artifacts.indexShot) lines.push(`入口截图: ${run.artifacts.indexShot}`);
  if (run.artifacts.indexState) lines.push(`入口页状态: ${JSON.stringify(run.artifacts.indexState)}`);
  return lines.join('\n');
}
