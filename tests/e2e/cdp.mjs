/**
 * 极简零依赖 Chrome DevTools Protocol 客户端（Node 24 内置 fetch + WebSocket）。
 * 仅用于本机 localhost 前端核验，不连接任何外部目标。
 */

import { spawn } from 'node:child_process';
import { existsSync, readFileSync, mkdirSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';

export const CHROME_CANDIDATES = [
  process.env.CHROME_BIN,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
].filter(Boolean);

export function findChromeBin() {
  return CHROME_CANDIDATES.find((p) => existsSync(p)) ?? null;
}

/**
 * 启动一个带远程调试端口的本机 Chrome（headless=new）。
 * 使用端口 0 + DevToolsActivePort 文件发现实际端口。
 */
export async function launchChrome({ profileDir, extraArgs = [], headless = true } = {}) {
  const bin = findChromeBin();
  if (!bin) {
    throw new Error('未找到本机 Chrome/Chromium；可设置环境变量 CHROME_BIN 指向可执行文件。');
  }
  mkdirSync(profileDir, { recursive: true });
  const portFile = join(profileDir, 'DevToolsActivePort');
  try { rmSync(portFile, { force: true }); } catch { /* ignore */ }

  const args = [
    `--user-data-dir=${profileDir}`,
    '--remote-debugging-port=0',
    headless ? '--headless=new' : '--headless=old',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-popup-blocking',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-sync',
    '--window-size=1440,900',
    'about:blank',
    ...extraArgs,
  ];

  const proc = spawn(bin, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  let stderr = '';
  proc.stderr.on('data', (chunk) => {
    stderr += chunk.toString();
    if (stderr.length > 8000) stderr = stderr.slice(-8000);
  });

  let port = 0;
  for (let i = 0; i < 150; i += 1) {
    if (proc.exitCode !== null) {
      throw new Error(`Chrome 启动后立即退出(code=${proc.exitCode})。stderr 末尾:\n${stderr}`);
    }
    if (existsSync(portFile)) {
      const lines = readFileSync(portFile, 'utf8').trim().split(/\r?\n/);
      port = Number(lines[0]);
      if (port > 0) break;
    }
    await sleep(100);
  }
  if (!port) throw new Error(`等待 DevToolsActivePort 超时。stderr 末尾:\n${stderr}`);

  const baseUrl = `http://127.0.0.1:${port}`;
  for (let i = 0; i < 60; i += 1) {
    try {
      const r = await fetch(`${baseUrl}/json/version`);
      if (r.ok) break;
    } catch { /* retry */ }
    await sleep(100);
  }

  return {
    bin,
    proc,
    baseUrl,
    profileDir,
    stderr: () => stderr,
    async close() {
      if (proc.killed || proc.exitCode !== null) return;
      proc.kill('SIGTERM');
      await Promise.race([
        new Promise((resolve) => proc.once('exit', resolve)),
        sleep(3000),
      ]);
      if (proc.exitCode === null) proc.kill('SIGKILL');
    },
  };
}

export async function listTargets(baseUrl) {
  const r = await fetch(`${baseUrl}/json`);
  if (!r.ok) throw new Error(`GET /json 失败: ${r.status}`);
  return r.json();
}

export async function findPageTarget(baseUrl, urlIncludes) {
  const targets = await listTargets(baseUrl);
  return targets.find((t) => t.type === 'page' && (!urlIncludes || t.url.includes(urlIncludes))) ?? null;
}

/** 通过 HTTP 端点新建一个 about:blank 页面目标（随后可注入探针再导航）。 */
export async function createPageTarget(baseUrl, url = 'about:blank') {
  const endpoint = `${baseUrl}/json/new?${encodeURIComponent(url)}`;
  let r = await fetch(endpoint, { method: 'PUT' });
  if (r.status === 405 || !r.ok) {
    r = await fetch(endpoint);
  }
  if (!r.ok) throw new Error(`新建页面目标失败: ${r.status} ${await r.text().catch(() => '')}`);
  return r.json();
}

export class CdpSession {
  constructor(wsUrl) {
    this.wsUrl = wsUrl;
    this.ws = new WebSocket(wsUrl);
    this.nextId = 0;
    this.pending = new Map();
    this.eventHandlers = new Set();
    this.ready = new Promise((resolve, reject) => {
      this.ws.addEventListener('open', () => resolve());
      this.ws.addEventListener('error', (e) => reject(new Error(`CDP WebSocket 错误: ${e.message ?? 'unknown'}`)));
    });
    this.ws.addEventListener('message', (event) => {
      let msg;
      try { msg = JSON.parse(event.data); } catch { return; }
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(`CDP ${msg.method ?? ''} 错误: ${JSON.stringify(msg.error)}`));
        else resolve(msg.result);
        return;
      }
      for (const handler of this.eventHandlers) {
        try { handler(msg); } catch { /* 监听器异常不影响驱动 */ }
      }
    });
  }

  onEvent(handler) {
    this.eventHandlers.add(handler);
    return () => this.eventHandlers.delete(handler);
  }

  async send(method, params = {}) {
    await this.ready;
    const id = (this.nextId += 1);
    const payload = JSON.stringify({ id, method, params });
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(payload);
    });
  }

  async enableRuntime() {
    await this.send('Runtime.enable');
    await this.send('Page.enable');
  }

  /**
   * 在页面任何脚本执行前注入探针：包裹全局 CSSStyleSheet 构造器并计数。
   * 计数保存在 window.__SHEET_PROBE__ = { count, stacks: [] }。
   */
  async installSheetProbe() {
    const source = `
      (() => {
        if (window.__SHEET_PROBE__) return;
        const Orig = window.CSSStyleSheet;
        const probe = { count: 0, stacks: [], wrapped: true };
        window.__SHEET_PROBE__ = probe;
        if (typeof Orig !== 'function') return;
        function WrappedCSSStyleSheet(...args) {
          const sheet = new Orig(...args);
          probe.count += 1;
          try { probe.stacks.push((new Error()).stack.split('\\n').slice(1, 6).join(' | ')); } catch {}
          return sheet;
        }
        WrappedCSSStyleSheet.prototype = Orig.prototype;
        try {
          Object.setPrototypeOf(WrappedCSSStyleSheet, Orig);
        } catch {}
        window.CSSStyleSheet = WrappedCSSStyleSheet;
      })();
    `;
    await this.send('Page.addScriptToEvaluateOnNewDocument', { source });
  }

  async navigate(url) {
    const result = await this.send('Page.navigate', { url });
    if (result.errorText) throw new Error(`导航失败 ${url}: ${result.errorText}`);
    return result;
  }

  /** 执行表达式并按值返回；页面抛错时抛出带描述的异常。 */
  async eval(expression, { awaitPromise = true, userGesture = true, returnByValue = true } = {}) {
    const result = await this.send('Runtime.evaluate', {
      expression,
      awaitPromise,
      userGesture,
      returnByValue,
    });
    if (result.exceptionDetails) {
      const ed = result.exceptionDetails;
      const desc = ed.exception?.description ?? ed.text ?? '未知异常';
      const err = new Error(`页面脚本异常: ${desc}`);
      err.exceptionDetails = ed;
      throw err;
    }
    return result.result?.value;
  }

  async waitFor(expression, { timeout = 15000, interval = 120, label = 'condition' } = {}) {
    const deadline = Date.now() + timeout;
    let lastError = null;
    while (Date.now() < deadline) {
      try {
        const value = await this.eval(expression, { awaitPromise: false });
        if (value) return value;
      } catch (err) {
        lastError = err;
      }
      await sleep(interval);
    }
    throw new Error(`等待条件超时[${label}]${lastError ? `: ${lastError.message}` : ''}`);
  }

  async close() {
    try { this.ws.close(); } catch { /* ignore */ }
  }
}

export async function connectSession(target) {
  if (!target?.webSocketDebuggerUrl) throw new Error('目标缺少 webSocketDebuggerUrl');
  const session = new CdpSession(target.webSocketDebuggerUrl);
  await session.ready;
  return session;
}

/** 收集页面 console 与未捕获异常，输出到测试报告时使用。 */
export function attachConsoleCapture(session, sink = []) {
  session.onEvent((msg) => {
    if (msg.method === 'Runtime.consoleAPICalled') {
      const args = (msg.params.args ?? []).map((a) => a.value ?? a.description ?? '').join(' ');
      sink.push(`[console.${msg.params.type}] ${args}`);
    } else if (msg.method === 'Runtime.exceptionThrown') {
      sink.push(`[uncaught] ${msg.params.exceptionDetails?.exception?.description ?? msg.params.exceptionDetails?.text}`);
    }
  });
  session.send('Runtime.enable').catch(() => {});
}
