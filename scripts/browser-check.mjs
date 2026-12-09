/**
 * browser-check.mjs — 真实 Chrome（headless）CDP 核验工具。
 *
 * 提供两层能力：
 *  - startChromePage()：启动零依赖静态服务 + 本机 Chrome，CDP 导航到指定路径，
 *    返回 evaluate/cleanup，供 test/index-smoke.test.mjs 等端到端测试复用；
 *  - runBrowserCheck()：打开 /browser/browser-tests.html，等待
 *    window.__BROWSER_TEST_REPORT__ 并逐条输出（npm run test:browser 的 CLI 入口）。
 *
 * 零 npm 依赖（Node 内置 fetch / WebSocket / child_process）；仅访问 127.0.0.1；
 * 使用独立临时 user-data-dir；结束后清理进程、临时目录与服务。
 */

import { spawn } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createStaticServer } from './serve.mjs';

const CHROME_CANDIDATES = [
  process.env.CHROME_PATH,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
].filter(Boolean);

export const CHROME_PATH = CHROME_CANDIDATES.find((p) => existsSync(p)) ?? null;
export const BROWSER_TEST_PATH = '/browser/browser-tests.html';
const REPORT_POLL_MS = 250;
const REPORT_TIMEOUT_MS = 60_000;
const CHROME_START_TIMEOUT_MS = 15_000;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const defaultLog = (line) => process.stdout.write(`${line}\n`);

async function fetchJson(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`GET ${url} -> ${response.status}`);
  return response.json();
}

/** 最小 CDP 客户端（基于 Node 24 全局 WebSocket）。 */
export class CdpClient {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.nextId = 0;
    this.pending = new Map();
    this.consoleMessages = [];
    this.exceptions = [];
  }

  ready() {
    return new Promise((resolve, reject) => {
      this.ws.addEventListener('open', () => resolve());
      this.ws.addEventListener('error', (event) => reject(new Error(`WebSocket error: ${event.message ?? 'unknown'}`)));
    });
  }

  connect() {
    this.ws.addEventListener('message', (event) => {
      let message;
      try {
        message = JSON.parse(event.data);
      } catch {
        return;
      }
      if (message.id && this.pending.has(message.id)) {
        const { resolve, reject } = this.pending.get(message.id);
        this.pending.delete(message.id);
        if (message.error) {
          reject(new Error(`${message.method ?? 'CDP'}: ${message.error.message ?? JSON.stringify(message.error)}`));
        } else {
          resolve(message.result);
        }
        return;
      }
      if (message.method === 'Runtime.consoleAPICalled') {
        this.consoleMessages.push(message.params);
      } else if (message.method === 'Runtime.exceptionThrown') {
        this.exceptions.push(message.params.exceptionDetails);
      }
    });
  }

  send(method, params = {}) {
    const id = (this.nextId += 1);
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  async evaluate(expression) {
    const result = await this.send('Runtime.evaluate', {
      expression,
      returnByValue: true,
      awaitPromise: true,
    });
    if (result.exceptionDetails) {
      throw new Error(result.exceptionDetails.exception?.description ?? result.exceptionDetails.text ?? 'evaluate exception');
    }
    return result.result?.value;
  }

  close() {
    try {
      this.ws.close();
    } catch {
      /* ignore */
    }
  }
}

async function waitForDevToolsPort(userDataDir, deadline) {
  const portFile = path.join(userDataDir, 'DevToolsActivePort');
  while (Date.now() < deadline) {
    try {
      const text = readFileSync(portFile, 'utf8');
      const port = Number(text.split('\n')[0].trim());
      if (Number.isInteger(port) && port > 0) return port;
    } catch {
      /* Chrome 尚未写出端口文件 */
    }
    await sleep(120);
  }
  throw new Error('等待 Chrome DevTools 端口超时');
}

/**
 * 启动静态服务与 headless Chrome，导航到 pathname，返回 CDP 句柄与清理函数。
 * @param {object} [options]
 * @param {string} [options.pathname='/']
 * @param {(line:string)=>void} [options.log]
 */
export async function startChromePage(options = {}) {
  const pathname = options.pathname ?? '/';
  const log = options.log ?? defaultLog;
  if (!CHROME_PATH) {
    throw new Error(`未找到 Chrome/Chromium（候选：${CHROME_CANDIDATES.join(' , ')}）；可设置 CHROME_PATH。`);
  }

  const server = createStaticServer();
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  const port = server.address().port;
  const baseUrl = `http://127.0.0.1:${port}`;
  const targetUrl = `${baseUrl}${pathname}`;

  const userDataDir = mkdtempSync(path.join(tmpdir(), 'drag-lab-chrome-'));
  const chrome = spawn(
    CHROME_PATH,
    [
      '--headless=new',
      '--disable-gpu',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-extensions',
      '--disable-background-networking',
      '--window-size=1440,1000',
      '--remote-debugging-port=0',
      `--user-data-dir=${userDataDir}`,
      'about:blank',
    ],
    { stdio: ['ignore', 'pipe', 'pipe'] },
  );
  let chromeStderr = '';
  chrome.stderr.on('data', (chunk) => {
    chromeStderr += chunk.toString();
  });
  chrome.on('exit', (code) => {
    if (code !== 0 && code !== null) chromeStderr += `\n[chrome exited code=${code}]`;
  });

  const cleanup = async () => {
    try {
      cdp?.close();
    } catch {
      /* ignore */
    }
    try {
      chrome.kill('SIGTERM');
      await sleep(120);
      if (!chrome.killed) chrome.kill('SIGKILL');
    } catch {
      /* ignore */
    }
    try {
      rmSync(userDataDir, { recursive: true, force: true });
    } catch {
      /* ignore */
    }
    await new Promise((resolve) => server.close(resolve));
  };

  let cdp = null;
  try {
    const cdpPort = await waitForDevToolsPort(userDataDir, Date.now() + CHROME_START_TIMEOUT_MS);
    const versionInfo = await fetchJson(`http://127.0.0.1:${cdpPort}/json/version`);
    log(`[browser-check] CDP ${versionInfo.Browser ?? 'unknown'} @ ${cdpPort}`);

    let targets = [];
    for (let i = 0; i < 50; i += 1) {
      try {
        targets = await fetchJson(`http://127.0.0.1:${cdpPort}/json/list`);
        if (Array.isArray(targets) && targets.some((t) => t.type === 'page')) break;
      } catch {
        /* 列表尚未就绪 */
      }
      await sleep(100);
    }
    const pageTarget = targets.find((t) => t.type === 'page') ?? targets[0];
    if (!pageTarget?.webSocketDebuggerUrl) {
      throw new Error(`未找到可用的 page target：\n${JSON.stringify(targets, null, 2)}`);
    }

    cdp = new CdpClient(pageTarget.webSocketDebuggerUrl);
    cdp.connect();
    await cdp.ready();
    await cdp.send('Runtime.enable');
    await cdp.send('Page.enable');
    await cdp.send('Page.navigate', { url: targetUrl });
    log(`[browser-check] 已导航 ${targetUrl}`);

    return {
      baseUrl,
      targetUrl,
      cdp,
      evaluate: (expression) => cdp.evaluate(expression),
      consoleMessages: () => cdp.consoleMessages,
      exceptions: () => cdp.exceptions,
      chromeStderr: () => chromeStderr,
      cleanup,
    };
  } catch (error) {
    await cleanup();
    throw error;
  }
}

/** 等待页面内某个轮询表达式返回真值（返回其值）。 */
export async function waitForPageValue(page, expression, { timeoutMs = 30_000, intervalMs = 250 } = {}) {
  const deadline = Date.now() + timeoutMs;
  let last = null;
  while (Date.now() < deadline) {
    last = await page.evaluate(expression);
    if (last) return last;
    await sleep(intervalMs);
  }
  return last;
}

/**
 * 打开浏览器断言页并等待 window.__BROWSER_TEST_REPORT__，打印逐条结果。
 * @returns {Promise<{ok:boolean, skipped?:boolean, reason?:string, report?:object, diagnostics?:object}>}
 */
export async function runBrowserCheck(options = {}) {
  const log = options.log ?? defaultLog;
  if (!CHROME_PATH) {
    const reason = `未找到 Chrome/Chromium（候选：${CHROME_CANDIDATES.join(' , ')}）；可设置 CHROME_PATH。`;
    log(`⚠ ${reason}`);
    return { ok: false, skipped: true, reason };
  }

  let page;
  try {
    page = await startChromePage({ pathname: BROWSER_TEST_PATH, log });
  } catch (error) {
    log(`\n✗ browser-check 启动失败：${error?.stack ?? error}`);
    return { ok: false, error: String(error?.stack ?? error) };
  }

  try {
    const raw = await waitForPageValue(
      page,
      'window.__BROWSER_TEST_REPORT__ ? JSON.stringify(window.__BROWSER_TEST_REPORT__) : null',
      { timeoutMs: REPORT_TIMEOUT_MS, intervalMs: REPORT_POLL_MS },
    );
    let report = null;
    if (raw) {
      try {
        report = typeof raw === 'string' ? JSON.parse(raw) : raw;
      } catch {
        report = null;
      }
    }

    if (!report) {
      const exceptions = page.exceptions().map(
        (ex) => ex.exceptionDetails?.exception?.description ?? ex.text ?? String(ex),
      );
      const diagnostics = { exceptions, chromeStderrTail: page.chromeStderr().split('\n').slice(-15).join('\n') };
      log('\n✗ 超时：未收到 window.__BROWSER_TEST_REPORT__');
      for (const item of exceptions) log(`页面异常：${item}`);
      if (diagnostics.chromeStderrTail.trim()) log(`Chrome stderr 尾部：\n${diagnostics.chromeStderrTail}`);
      return { ok: false, report: null, diagnostics };
    }

    log('\n──────────────────── 浏览器断言结果（真实 Chrome） ────────────────────');
    for (const [index, item] of report.checks.entries()) {
      log(`  ${item.ok ? 'PASS' : 'FAIL'}  ${String(index + 1).padStart(2, '0')}  ${item.name}`);
      if (!item.ok && item.detail) {
        log(`          └─ ${item.detail.split('\n').join('\n             ')}`);
      }
    }
    log('──────────────────────────────────────────────────────────────────────');
    log(`  合计：${report.passed}/${report.total} 通过（失败 ${report.failed}）`);
    if (report.userAgent) log(`  UA：${report.userAgent}`);

    const errorLogs = page.consoleMessages().filter((m) => m.type === 'error');
    const diagnostics = {
      exceptions: page.exceptions().map(
        (ex) => ex.exceptionDetails?.exception?.description ?? ex.text ?? String(ex),
      ),
      consoleErrors: errorLogs
        .map((m) => (m.args ?? []).map((a) => a.value ?? a.description ?? '').join(' '))
        .slice(0, 10),
    };
    for (const item of diagnostics.exceptions) log(`\n页面未捕获异常：${item}`);
    if (diagnostics.consoleErrors.length) {
      log('\n页面 console error（最多 10 条）：');
      for (const text of diagnostics.consoleErrors) log(`  [error] ${text.slice(0, 500)}`);
    }

    log(report.ok ? '\n✓ 浏览器测试全部通过' : '\n✗ 浏览器测试存在失败项');
    return { ok: Boolean(report.ok) && diagnostics.exceptions.length === 0, report, diagnostics };
  } catch (error) {
    log(`\n✗ browser-check 执行失败：${error?.stack ?? error}`);
    return { ok: false, error: String(error?.stack ?? error) };
  } finally {
    await page.cleanup();
  }
}

// CLI 直接运行时：执行并按结果退出。
const isMain =
  process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);

if (isMain) {
  runBrowserCheck().then((result) => {
    if (result.skipped) process.exit(2);
    process.exit(result.ok ? 0 : 1);
  });
}
