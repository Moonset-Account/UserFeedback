/**
 * cdp-utils.mjs —— 零依赖的本地核验工具：
 *  - 启动 python3 静态服务器（仅 127.0.0.1）；
 *  - 启动本机已安装的 Google Chrome / Chromium（独立临时 user-data-dir）；
 *  - 用 Node 24 内置 WebSocket 实现最小 CDP 客户端。
 * 不下载任何东西，不访问外部网络。
 */

import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { setTimeout as sleep } from 'node:timers/promises';

export const WORKSPACE_ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');

const CHROME_CANDIDATES = [
  process.env.CHROME_BIN,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
  'google-chrome',
  'chromium',
].filter(Boolean);

export function findChrome() {
  for (const candidate of CHROME_CANDIDATES) {
    if (candidate.includes('/') || candidate.includes('\\')) {
      if (existsSync(candidate)) return candidate;
    } else {
      return candidate; // 交给 PATH 解析
    }
  }
  throw new Error('未找到 Chrome/Chromium；可设置环境变量 CHROME_BIN 指向浏览器可执行文件');
}

export async function startStaticServer(port = 8123) {
  const server = spawn(
    'python3',
    ['-m', 'http.server', String(port), '--bind', '127.0.0.1'],
    { cwd: WORKSPACE_ROOT, stdio: ['ignore', 'ignore', 'pipe'] },
  );
  let stderr = '';
  server.stderr?.on('data', (chunk) => { stderr += chunk.toString(); });

  const deadline = Date.now() + 15_000;
  let lastError;
  while (Date.now() < deadline) {
    if (server.exitCode !== null) {
      throw new Error(`静态服务器提前退出（code=${server.exitCode}）：${stderr.slice(-500)}`);
    }
    try {
      const response = await fetch(`http://127.0.0.1:${port}/index.html`);
      if (response.ok) return { port, stop: () => server.kill('SIGTERM') };
    } catch (error) {
      lastError = error;
    }
    await sleep(150);
  }
  server.kill('SIGTERM');
  throw new Error(`静态服务器在 127.0.0.1:${port} 未就绪：${lastError?.message ?? ''}`);
}

export class CDPClient {
  constructor(ws) {
    this.ws = ws;
    this.nextId = 1;
    this.pending = new Map();
    this.eventHandlers = [];
    ws.addEventListener('message', (event) => {
      let message;
      try {
        message = JSON.parse(event.data);
      } catch {
        return;
      }
      if (message.id && this.pending.has(message.id)) {
        const { resolve, reject } = this.pending.get(message.id);
        this.pending.delete(message.id);
        if (message.error) reject(new Error(`CDP ${message.id} 错误: ${JSON.stringify(message.error)}`));
        else resolve(message.result);
      } else if (message.method) {
        for (const handler of this.eventHandlers) handler(message);
      }
    });
  }

  static async connect(url) {
    const ws = new WebSocket(url);
    await new Promise((resolve, reject) => {
      ws.addEventListener('open', resolve, { once: true });
      ws.addEventListener('error', () => reject(new Error(`无法连接 CDP WebSocket: ${url}`)), { once: true });
    });
    return new CDPClient(ws);
  }

  onEvent(handler) {
    this.eventHandlers.push(handler);
  }

  send(method, params = {}) {
    const id = this.nextId += 1;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  async evaluate(expression, { awaitPromise = true } = {}) {
    const result = await this.send('Runtime.evaluate', {
      expression,
      awaitPromise,
      returnByValue: true,
    });
    if (result.exceptionDetails) {
      const detail = result.exceptionDetails;
      const text = detail.exception?.description ?? detail.text ?? JSON.stringify(detail);
      throw new Error(`页面脚本异常：${text}`);
    }
    return result.result?.value;
  }

  async getMetrics() {
    const result = await this.send('Performance.getMetrics');
    const map = {};
    for (const metric of result.metrics) map[metric.name] = metric.value;
    return map;
  }

  close() {
    try { this.ws.close(); } catch { /* noop */ }
  }
}

export async function launchChrome(url, { width = 1440, height = 1000, port = 0 } = {}) {
  const chromeBin = findChrome();
  const userDataDir = join(tmpdir(), `ruler-cdp-${process.pid}-${Date.now()}`);
  mkdirSync(userDataDir, { recursive: true });

  const proc = spawn(chromeBin, [
    '--headless=new',
    `--remote-debugging-port=${port}`,
    `--user-data-dir=${userDataDir}`,
    `--window-size=${width},${height}`,
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-sync',
    '--disable-default-apps',
    '--mute-audio',
    '--force-color-profile=srgb',
    url,
  ], { stdio: ['ignore', 'pipe', 'pipe'] });

  let chromeStderr = '';
  proc.stderr?.on('data', (chunk) => { chromeStderr += chunk.toString(); });

  const deadline = Date.now() + 20_000;
  let debugPort = 0;
  while (Date.now() < deadline) {
    if (proc.exitCode !== null) {
      throw new Error(`Chrome 提前退出 code=${proc.exitCode}：${chromeStderr.slice(-800)}`);
    }
    const portFile = join(userDataDir, 'DevToolsActivePort');
    if (existsSync(portFile)) {
      const lines = readFileSync(portFile, 'utf8').trim().split('\n');
      debugPort = Number(lines[0]);
      if (debugPort > 0) break;
    }
    await sleep(120);
  }
  if (!debugPort) throw new Error(`未拿到 Chrome DevTools 端口：${chromeStderr.slice(-400)}`);

  let targets;
  const listDeadline = Date.now() + 10_000;
  while (Date.now() < listDeadline) {
    try {
      const response = await fetch(`http://127.0.0.1:${debugPort}/json/list`);
      targets = await response.json();
      if (Array.isArray(targets) && targets.length > 0) break;
    } catch { /* 等待 DevTools 就绪 */ }
    await sleep(150);
  }

  const target =
    targets?.find((t) => t.type === 'page' && t.url.includes('127.0.0.1')) ??
    targets?.find((t) => t.type === 'page') ??
    targets?.[0];
  if (!target?.webSocketDebuggerUrl) {
    throw new Error(`未找到可调试页面目标：${JSON.stringify(targets?.map((t) => ({ type: t.type, url: t.url })))}`);
  }

  const client = await CDPClient.connect(target.webSocketDebuggerUrl);
  await client.send('Runtime.enable');
  await client.send('Page.enable');
  await client.send('Performance.enable');
  await client.send('Log.enable').catch(() => { /* 旧版 Chrome 可能无 Log 域 */ });

  const pageErrors = [];
  const consoleMessages = [];
  client.onEvent((message) => {
    if (message.method === 'Runtime.exceptionThrown') {
      const d = message.params.exceptionDetails;
      pageErrors.push(d?.exception?.description ?? d?.text ?? 'exception');
    } else if (message.method === 'Runtime.consoleAPICalled') {
      const p = message.params;
      const text = (p.args ?? []).map((a) => a.value ?? a.description ?? a.type).join(' ');
      consoleMessages.push({ type: p.type, text: text.slice(0, 1000) });
    } else if (message.method === 'Log.entryAdded') {
      const e = message.params.entry;
      if (e.level === 'error' || e.level === 'warning') {
        consoleMessages.push({ type: `log-${e.level}`, text: `${e.source}: ${e.text} ${e.url ?? ''}`.slice(0, 1000) });
      }
    }
  });

  return {
    client,
    pageErrors,
    consoleMessages,
    debugPort,
    userDataDir,
    stop: () => {
      client.close();
      proc.kill('SIGTERM');
      setTimeout(() => { try { rmSync(userDataDir, { recursive: true, force: true }); } catch { /* noop */ } }, 500);
    },
  };
}

export async function waitForPageExpression(client, expression, { timeout = 30_000, interval = 250 } = {}) {
  const deadline = Date.now() + timeout;
  let lastError;
  while (Date.now() < deadline) {
    try {
      const value = await client.evaluate(expression, { awaitPromise: false });
      if (value) return value;
    } catch (error) {
      lastError = error;
    }
    await sleep(interval);
  }
  throw new Error(`等待页面条件超时：${expression}${lastError ? `（${lastError.message}）` : ''}`);
}
