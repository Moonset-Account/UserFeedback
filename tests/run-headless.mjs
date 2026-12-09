#!/usr/bin/env node
/**
 * 无头浏览器核验器（零依赖，CDP over WebSocket）：
 *  1) 用 scripts/serve.mjs 在 127.0.0.1 启动静态服务；
 *  2) 查找本机 Chrome/Chromium/Edge（可用 CHROME_BIN 覆盖）；
 *  3) 以 --headless=new --remote-debugging-port 启动并直接打开
 *     /index.html?selftest=1（页面内 src/selftest.js 执行真实 DOM/Canvas 断言）；
 *  4) 通过 CDP 轮询 window.__SELFTEST_RESULT__，收集 console/异常，
 *     逐条打印 PASS/FAIL，并保存全页截图；
 *  5) 再导航到普通入口 /index.html（自动播放 24 次），等待后截取应用总览图
 *     并读取 window.FilmPreview.getDiagnostics() 作为旁证。
 *
 * 退出码：0 自测全部通过；1 有断言失败；2 环境不可用/CDP 失败。
 * 用法：node tests/run-headless.mjs [--no-app-shot]
 */
import { spawn } from 'node:child_process';
import { mkdirSync, writeFileSync, existsSync, mkdtempSync } from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { startServer } from '../scripts/serve.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, '..');
const artifactDir = path.join(__dirname, '.artifacts');
mkdirSync(artifactDir, { recursive: true });

const BROWSER_CANDIDATES = [
  process.env.CHROME_BIN,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/Applications/Brave Browser.app/Contents/MacOS/Brave Browser',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
  '/opt/homebrew/bin/chromium',
  '/opt/homebrew/bin/google-chrome',
].filter(Boolean);

const findBrowser = () => BROWSER_CANDIDATES.find((p) => {
  try { return existsSync(p); } catch { return false; }
}) || null;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function getFreePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.listen(0, '127.0.0.1', () => {
      const port = srv.address().port;
      srv.close(() => resolve(port));
    });
    srv.on('error', reject);
  });
}

async function waitForHttp(url, { timeoutMs = 20000, intervalMs = 250 } = {}) {
  const deadline = Date.now() + timeoutMs;
  let lastErr;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url);
      if (res.ok) return await res.json().catch(() => null);
    } catch (err) { lastErr = err; }
    await sleep(intervalMs);
  }
  throw new Error(`等待 CDP HTTP 端点超时 ${url}: ${lastErr && lastErr.message}`);
}

/** 最小 CDP 客户端：请求/响应 id 配对 + 事件回调。 */
class CDP {
  constructor(wsUrl) {
    this.wsUrl = wsUrl;
    this.ws = null;
    this.nextId = 0;
    this.pending = new Map();
    this.eventHandlers = [];
  }

  connect() {
    return new Promise((resolve, reject) => {
      const ws = new WebSocket(this.wsUrl);
      this.ws = ws;
      const onOpen = () => { ws.removeEventListener('error', onError); resolve(); };
      const onError = (e) => { ws.removeEventListener('open', onOpen); reject(new Error(`WebSocket 连接失败: ${e.message || e.type}`)); };
      ws.addEventListener('open', onOpen, { once: true });
      ws.addEventListener('error', onError, { once: true });
      ws.addEventListener('message', (ev) => {
        let msg;
        try { msg = JSON.parse(typeof ev.data === 'string' ? ev.data : Buffer.from(ev.data).toString()); }
        catch { return; }
        if (msg.id && this.pending.has(msg.id)) {
          const { resolve, reject } = this.pending.get(msg.id);
          this.pending.delete(msg.id);
          if (msg.error) reject(new Error(`${msg.method || 'CDP'} error: ${JSON.stringify(msg.error)}`));
          else resolve(msg.result);
        } else if (msg.method) {
          for (const h of this.eventHandlers) {
            try { h(msg); } catch { /* 事件处理异常不影响主流程 */ }
          }
        }
      });
    });
  }

  onEvent(handler) { this.eventHandlers.push(handler); }

  send(method, params = {}) {
    const id = ++this.nextId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  async evaluate(expression) {
    const res = await this.send('Runtime.evaluate', {
      expression,
      returnByValue: true,
      awaitPromise: true,
    });
    if (res.exceptionDetails) {
      throw new Error(`页面求值异常: ${res.exceptionDetails.text} ${res.exceptionDetails.exception?.description || ''}`);
    }
    return res.result?.value;
  }

  async screenshot(filePath, { fullPage = true } = {}) {
    const res = await this.send('Page.captureScreenshot', {
      format: 'png',
      captureBeyondViewport: fullPage,
    });
    writeFileSync(filePath, Buffer.from(res.data, 'base64'));
  }

  close() {
    try { this.ws.close(); } catch { /* ignore */ }
  }
}

async function pickStaticPort() {
  for (let port = 8123; port <= 8143; port += 1) {
    try {
      const server = await startServer({ port, root });
      return { port, server };
    } catch { /* 占用则试下一个 */ }
  }
  throw new Error('8123–8143 均无法绑定本地静态服务');
}

async function main() {
  const args = process.argv.slice(2);
  const noAppShot = args.includes('--no-app-shot');

  const browser = findBrowser();
  if (!browser) {
    console.error('[browser-test] 未找到 Chrome/Chromium/Edge。请设置 CHROME_BIN，');
    console.error('[browser-test] 或用浏览器打开 http://127.0.0.1:8123/index.html?selftest=1 人工核验。');
    process.exit(2);
  }
  console.log(`[browser-test] 使用浏览器: ${browser}`);

  const { port: httpPort, server } = await pickStaticPort();
  const cdpPort = await getFreePort();
  const selftestUrl = `http://127.0.0.1:${httpPort}/index.html?selftest=1`;
  const appUrl = `http://127.0.0.1:${httpPort}/index.html`;
  const profileDir = mkdtempSync(path.join(artifactDir, 'chrome-profile-'));
  console.log(`[browser-test] 静态服务: http://127.0.0.1:${httpPort}`);
  console.log(`[browser-test] 自测目标: ${selftestUrl}`);

  const chromeArgs = [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-popup-blocking',
    '--force-device-scale-factor=1',
    '--window-size=1360,2400',
    '--disable-background-networking',
    '--disable-sync',
    '--disable-default-apps',
    '--disable-component-update',
    `--remote-debugging-port=${cdpPort}`,
    '--remote-allow-origins=*',
    `--user-data-dir=${profileDir}`,
    selftestUrl,
  ];
  const chrome = spawn(browser, chromeArgs, { stdio: ['ignore', 'pipe', 'pipe'] });
  let chromeStderr = '';
  let chromeExited = null;
  chrome.stderr.on('data', (d) => { chromeStderr += d.toString(); });
  chrome.on('error', (err) => { console.error('[browser-test] 浏览器启动失败:', err.message); });
  chrome.on('exit', (code, signal) => { chromeExited = { code, signal }; });

  let cdp = null;
  let exitCode = 2;
  try {
    // Rosetta 下的 x64 Chrome 启动可能较慢；给 DevTools 端点 60s。
    await waitForHttp(`http://127.0.0.1:${cdpPort}/json/version`, { timeoutMs: 60000 });
    const targets = await waitForHttp(`http://127.0.0.1:${cdpPort}/json/list`, { timeoutMs: 15000 });
    const page = (Array.isArray(targets) ? targets : []).find(
      (t) => t.type === 'page' && t.url.includes('selftest=1'),
    ) || (Array.isArray(targets) ? targets.find((t) => t.type === 'page') : null);
    if (!page || !page.webSocketDebuggerUrl) throw new Error('未找到自测页 target');

    cdp = new CDP(page.webSocketDebuggerUrl);
    await cdp.connect();
    await cdp.send('Runtime.enable');
    await cdp.send('Page.enable');
    await cdp.send('Log.enable');
    await cdp.send('Network.enable');

    const consoleLines = [];
    const exceptions = [];
    const badHttp = [];
    const failedRequests = [];
    cdp.onEvent((msg) => {
      if (msg.method === 'Runtime.consoleAPICalled') {
        const text = (msg.params.args || []).map((a) => a.value ?? a.description ?? '').join(' ');
        consoleLines.push(`[console.${msg.params.type}] ${text}`);
      } else if (msg.method === 'Runtime.exceptionThrown') {
        const d = msg.params.exceptionDetails || {};
        exceptions.push(`${d.text} ${d.exception?.description || ''}`.trim());
      } else if (msg.method === 'Log.entryAdded' && msg.params.entry?.level === 'error') {
        const e = msg.params.entry;
        exceptions.push(`[Log] ${e.text} ${e.url ? `@${e.url}` : ''}`);
      } else if (msg.method === 'Network.responseReceived') {
        const r = msg.params.response || {};
        if (r.status >= 400) badHttp.push(`${r.status} ${r.url}`);
      } else if (msg.method === 'Network.loadingFailed') {
        failedRequests.push(`${msg.params.errorText} ${msg.params.requestId}`);
      }
    });

    const diagExpression = `(() => { try { return JSON.stringify({
      ready: document.readyState, title: document.title, href: location.href,
      hasApp: !!window.FilmPreview, hasResult: !!window.__SELFTEST_RESULT__,
      pageErrors: window.__pageErrors || null,
      moduleScripts: [...document.querySelectorAll('script[type=module]')].map((s) => s.src),
      reportLen: (document.getElementById('selftestReport') && document.getElementById('selftestReport').innerHTML.length) || 0,
      summary: (document.getElementById('selftestSummary') && document.getElementById('selftestSummary').textContent) || null,
      buildCount: (document.getElementById('buildCount') && document.getElementById('buildCount').textContent) || null
    }); } catch (e) { return 'DIAG_EXC ' + e.message + ' ' + (e.stack || ''); } })()`;

    // --diag：仅做 3s 页面探针并截图后退出，用于排查页面加载问题；
    // 常规核验路径直接进入结果轮询（超时分支会输出同样的诊断信息）。
    if (args.includes('--diag')) {
      await sleep(3000);
      try {
        const early = await cdp.evaluate(diagExpression);
        console.log('[browser-test] 3s 页面诊断:', early);
        if (badHttp.length) console.log('[browser-test] 4xx/5xx 响应:', badHttp.join(' | '));
        if (consoleLines.length) console.log('[browser-test] console:\n' + consoleLines.join('\n'));
        if (exceptions.length) console.log('[browser-test] 异常:\n' + exceptions.slice(0, 8).join('\n'));
        const diagShot = path.join(artifactDir, 'diag-selftest.png');
        await cdp.screenshot(diagShot, { fullPage: false });
        console.log(`[browser-test] 诊断截图: ${diagShot}`);
      } catch (err) {
        console.log('[browser-test] 早期诊断失败:', err.message);
      }
      console.log('[browser-test] --diag 结束');
      exitCode = 0;
      return;
    }

    // 轮询自测结果（套件为即时模式，通常数秒内完成）。
    let result = null;
    const deadline = Date.now() + 90000;
    while (Date.now() < deadline) {
      const raw = await cdp.evaluate(
        'window.__SELFTEST_RESULT__ ? JSON.stringify(window.__SELFTEST_RESULT__) : null',
      );
      if (raw) { result = JSON.parse(raw); break; }
      await sleep(400);
    }
    if (!result) {
      console.error('[browser-test] 90s 内未获得 window.__SELFTEST_RESULT__。');
      try {
        const finalDiag = await cdp.evaluate(diagExpression);
        console.error('[browser-test] 最终页面诊断:', finalDiag);
      } catch (err) {
        console.error('[browser-test] 最终诊断失败:', err.message);
      }
      if (consoleLines.length) console.error('[browser-test] 页面 console:\n' + consoleLines.join('\n'));
      if (badHttp.length) console.error('[browser-test] 4xx/5xx 响应:\n' + badHttp.join('\n'));
      if (failedRequests.length) console.error('[browser-test] 失败请求:\n' + failedRequests.join('\n'));
      console.error('[browser-test] 页面异常:', exceptions.slice(0, 8).join('\n') || '(无 CDP 异常)');
      console.error('[browser-test] Chrome stderr 尾部:\n', chromeStderr.slice(-1200));
      exitCode = 2;
    } else {
      for (const c of result.checks) {
        console.log(`  ${c.ok ? 'PASS' : 'FAIL'}  ${c.name}`);
        if (c.detail) console.log(`        ${String(c.detail).slice(0, 600)}`);
      }
      console.log(`[browser-test] 结果: ${result.passed}/${result.total} 通过（status=${result.ok ? 'pass' : 'fail'}）`);
      if (exceptions.length) {
        console.log('[browser-test] CDP 捕获页面异常:');
        exceptions.slice(0, 10).forEach((e) => console.log(`  ! ${e.slice(0, 300)}`));
      }
      const shotPath = path.join(artifactDir, 'selftest-full.png');
      try {
        await cdp.screenshot(shotPath);
        console.log(`[browser-test] 自测报告全页截图: ${shotPath}`);
      } catch (err) {
        console.warn('[browser-test] 自测截图失败（不影响断言）:', err.message);
      }
      exitCode = result.ok && exceptions.length === 0 ? 0 : 1;

      // 旁证：普通入口自动播放 24 次后的真实诊断与总览截图。
      if (!noAppShot) {
        try {
          await cdp.send('Page.navigate', { url: appUrl });
          await sleep(7000); // 350ms 延迟 + 24×80ms 播放 + 渲染
          const diagRaw = await cdp.evaluate(
            'window.FilmPreview ? JSON.stringify(window.FilmPreview.getDiagnostics()) : null',
          );
          if (diagRaw) {
            const diag = JSON.parse(diagRaw);
            console.log('[browser-test] 普通入口播放后诊断:', JSON.stringify({
              buildCount: diag.buildCount,
              builds: diag.builds.map((b) => `${b.key}#${b.seq}`),
              platePaintCalls: diag.platePaintCalls,
              translations: diag.translations,
              transformWrites: diag.transformWrites,
              pageErrors: diag.pageErrors,
            }));
          }
          const appShot = path.join(artifactDir, 'app-overview.png');
          await cdp.screenshot(appShot);
          console.log(`[browser-test] 普通入口总览截图: ${appShot}`);
        } catch (err) {
          console.warn('[browser-test] 普通入口旁证截图失败（不影响自测结论）:', err.message);
        }
      }
    }
  } catch (err) {
    console.error('[browser-test] CDP 核验失败:', err && err.stack || err);
    if (chromeExited) console.error('[browser-test] Chrome 已提前退出:', JSON.stringify(chromeExited));
    console.error(chromeStderr.slice(-1200));
    exitCode = 2;
  } finally {
    if (cdp) cdp.close();
    try { chrome.kill('SIGKILL'); } catch { /* ignore */ }
    server.close();
    // 清理临时 profile（Chrome 已被杀）。
    try {
      const { rmSync } = await import('node:fs');
      rmSync(profileDir, { recursive: true, force: true });
    } catch { /* 清理失败不影响结果 */ }
    process.exit(exitCode);
  }
}

main();
