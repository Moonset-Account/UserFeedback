// 极小 CDP 客户端：用 Node 内置 WebSocket 驱动本机 Chrome，无第三方依赖。
import { spawn } from 'node:child_process';
import { access, mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const CHROME_PATHS = [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary',
];

export async function findChrome() {
  for (const path of CHROME_PATHS) {
    try {
      await access(path);
      return path;
    } catch {
      // 继续找下一个
    }
  }
  return null;
}

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export async function launchChrome() {
  const binary = await findChrome();
  if (!binary) throw new Error('未找到本机 Chrome/Chromium');

  const profile = await mkdtemp(join(tmpdir(), 'recording-desk-profile-'));
  const child = spawn(
    binary,
    [
      '--headless=new',
      '--remote-debugging-port=0',
      '--remote-allow-origins=*',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-gpu',
      '--hide-scrollbars',
      '--window-size=1280,1400',
      `--user-data-dir=${profile}`,
      'about:blank',
    ],
    { stdio: ['ignore', 'pipe', 'pipe'] },
  );

  let port = null;
  const onData = (chunk) => {
    const match = /DevTools listening on ws:\/\/127\.0\.0\.1:(\d+)\//.exec(chunk.toString());
    if (match && port === null) port = Number(match[1]);
  };
  child.stderr.on('data', onData);

  for (let i = 0; i < 150 && port === null; i += 1) await delay(100);
  if (port === null) {
    child.kill('SIGKILL');
    throw new Error('Chrome 没有在预期时间内报告 DevTools 端口');
  }

  const origin = `http://127.0.0.1:${port}`;

  const close = async () => {
    try {
      child.kill('SIGKILL');
    } catch {
      // 已退出
    }
    await rm(profile, { recursive: true, force: true }).catch(() => {});
  };

  return { origin, child, close };
}

export async function openPage(browserOrigin) {
  const response = await fetch(`${browserOrigin}/json/new?about:blank`, { method: 'PUT' });
  if (!response.ok) throw new Error(`无法创建页面：HTTP ${response.status}`);
  const info = await response.json();
  return new CdpSession(info.webSocketDebuggerUrl);
}

export class CdpSession {
  constructor(url) {
    this.url = url;
    this.nextId = 1;
    this.pending = new Map();
    this.listeners = new Map();
    this.socket = new WebSocket(url);
    this.ready = new Promise((resolve, reject) => {
      this.socket.addEventListener('open', () => resolve());
      this.socket.addEventListener('error', (event) => reject(new Error(`WebSocket 错误：${event.message ?? ''}`)));
    });
    this.socket.addEventListener('message', (event) => this.#handle(JSON.parse(event.data)));
  }

  #handle(message) {
    if (message.id && this.pending.has(message.id)) {
      const { resolve, reject } = this.pending.get(message.id);
      this.pending.delete(message.id);
      if (message.error) reject(new Error(message.error.message));
      else resolve(message.result);
      return;
    }
    if (message.method) {
      for (const fn of this.listeners.get(message.method) ?? []) fn(message.params);
    }
  }

  on(method, fn) {
    if (!this.listeners.has(method)) this.listeners.set(method, new Set());
    this.listeners.get(method).add(fn);
    return () => this.listeners.get(method).delete(fn);
  }

  async send(method, params = {}) {
    await this.ready;
    const id = this.nextId;
    this.nextId += 1;
    const promise = new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      setTimeout(() => {
        if (this.pending.has(id)) {
          this.pending.delete(id);
          reject(new Error(`CDP 调用超时：${method}`));
        }
      }, 30_000).unref();
    });
    this.socket.send(JSON.stringify({ id, method, params }));
    return promise;
  }

  async evaluate(expression) {
    const result = await this.send('Runtime.evaluate', {
      expression,
      awaitPromise: true,
      returnByValue: true,
    });
    if (result.exceptionDetails) {
      throw new Error(`页面内求值失败：${result.exceptionDetails.text} ${result.result?.description ?? ''}`);
    }
    return result.result.value;
  }

  async waitFor(expression, { timeout = 10_000, label = expression } = {}) {
    const started = Date.now();
    let last = null;
    while (Date.now() - started < timeout) {
      const value = await this.evaluate(expression);
      if (value) return value;
      last = value;
      await delay(50);
    }
    throw new Error(`等待超时：${label}（最后值 ${JSON.stringify(last)}）`);
  }

  close() {
    try {
      this.socket.close();
    } catch {
      // 已关闭
    }
  }
}
