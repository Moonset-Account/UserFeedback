/**
 * 极简 Chrome DevTools Protocol 客户端（零依赖，使用 Node 24 内置 WebSocket/fetch）。
 * 仅用于对本机合成页面做前端功能/性能核验：启动临时用户目录的无头 Chrome，
 * 连接页面 target，收发 CDP 命令与网络/运行时事件。不访问任何外部目标。
 */
import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

export const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const CHROME_CANDIDATES = [
  process.env.CHROME_BIN,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
  '/opt/google/chrome/chrome',
].filter(Boolean);

export function findChromeBin() {
  for (const candidate of CHROME_CANDIDATES) {
    try {
      if (candidate && existsSync(candidate)) return candidate;
    } catch {
      /* ignore */
    }
  }
  return null;
}

/**
 * 启动无头 Chrome 并打开 url，返回 { session, proc, userDataDir, chromeBin }。
 */
export async function launchChrome(url, options = {}) {
  const chromeBin = options.chromeBin || findChromeBin();
  if (!chromeBin) {
    throw new Error(
      '未找到 Chrome/Chromium；可设置环境变量 CHROME_BIN 指向浏览器可执行文件后重试。'
    );
  }

  const userDataDir = mkdtempSync(join(tmpdir(), 'ruler-e2e-chrome-'));
  const args = [
    '--headless=new',
    '--disable-gpu',
    '--no-sandbox',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-sync',
    '--disable-component-update',
    '--disable-default-apps',
    '--disable-hang-monitor',
    '--password-store=basic',
    '--use-mock-keychain',
    '--window-size=1360,940',
    '--remote-debugging-port=0',
    `--user-data-dir=${userDataDir}`,
    url,
  ];

  const proc = spawn(chromeBin, args, {
    stdio: ['ignore', 'pipe', 'pipe'],
    detached: true,
  });
  let chromeStderr = '';
  proc.stderr?.on('data', (chunk) => {
    chromeStderr += chunk.toString();
    if (options.keepChromeLogs) process.stderr.write(`[chrome] ${chunk}`);
  });
  proc.stdout?.on('data', () => {});

  // Chrome 把实际调试端口写入 <user-data-dir>/DevToolsActivePort（首行）。
  const portFile = join(userDataDir, 'DevToolsActivePort');
  let debugPort = null;
  for (let i = 0; i < 200; i += 1) {
    if (existsSync(portFile)) {
      try {
        const text = readFileSync(portFile, 'utf8').trim();
        const firstLine = text.split('\n')[0].trim();
        if (/^\d+$/.test(firstLine)) {
          debugPort = Number(firstLine);
          break;
        }
      } catch {
        /* 端口文件尚未写完 */
      }
    }
    if (proc.exitCode !== null) {
      throw new Error(`Chrome 提前退出（code=${proc.exitCode}）。stderr 摘要：\n${chromeStderr.slice(-2000)}`);
    }
    await sleep(50);
  }
  if (!debugPort) {
    await killProcessGroup(proc);
    throw new Error(`等待 Chrome DevTools 端口超时。stderr 摘要：\n${chromeStderr.slice(-2000)}`);
  }

  // 等待 DevTools HTTP 端点就绪，并等到我们传入 URL 对应的 page target。
  const base = `http://127.0.0.1:${debugPort}`;
  const expectedOrigin = new URL(url).origin;
  let targets = null;
  let pageTarget = null;
  for (let i = 0; i < 200; i += 1) {
    try {
      const response = await fetch(`${base}/json/list`);
      if (response.ok) {
        targets = await response.json();
        if (Array.isArray(targets) && targets.length > 0) {
          pageTarget =
            targets.find((t) => t.type === 'page' && t.url && t.url.startsWith(expectedOrigin)) ||
            null;
          if (pageTarget?.webSocketDebuggerUrl) break;
        }
      }
    } catch {
      /* 端点尚未就绪 */
    }
    await sleep(50);
  }
  if (!targets) {
    await killProcessGroup(proc);
    throw new Error('无法从 Chrome /json/list 获取 target 列表');
  }
  if (!pageTarget) {
    pageTarget =
      targets.find((t) => t.type === 'page' && t.webSocketDebuggerUrl) ||
      targets.find((t) => t.webSocketDebuggerUrl);
  }
  if (!pageTarget?.webSocketDebuggerUrl) {
    await killProcessGroup(proc);
    throw new Error(`未找到可连接的 page target：${JSON.stringify(targets.map((t) => ({ type: t.type, url: t.url })))}`);
  }

  const session = await CDPSession.connect(pageTarget.webSocketDebuggerUrl);

  return {
    session,
    proc,
    userDataDir,
    chromeBin,
    debugPort,
    async close() {
      try {
        await session.close();
      } catch {
        /* ignore */
      }
      await killProcessGroup(proc);
      try {
        rmSync(userDataDir, { recursive: true, force: true });
      } catch {
        /* 临时目录清理尽力而为 */
      }
    },
  };
}

async function killProcessGroup(proc) {
  if (proc.killed || proc.exitCode !== null) return;
  try {
    process.kill(-proc.pid, 'SIGTERM');
  } catch {
    try {
      proc.kill('SIGTERM');
    } catch {
      /* ignore */
    }
  }
  await sleep(120);
  if (proc.exitCode === null) {
    try {
      process.kill(-proc.pid, 'SIGKILL');
    } catch {
      proc.kill('SIGKILL');
    }
  }
}

/** 单 target 的 CDP 会话：请求/响应配对 + 事件订阅。 */
export class CDPSession {
  constructor(ws) {
    this.ws = ws;
    this.nextId = 0;
    this.pending = new Map();
    this.handlers = new Map();
    this.closed = false;

    ws.addEventListener('message', (event) => {
      let message;
      try {
        message = JSON.parse(typeof event.data === 'string' ? event.data : Buffer.from(event.data).toString());
      } catch {
        return;
      }
      if (message.id && this.pending.has(message.id)) {
        const { resolve, reject } = this.pending.get(message.id);
        this.pending.delete(message.id);
        if (message.error) {
          reject(new Error(`CDP ${message.method || ''} 错误: ${message.error.message} ${JSON.stringify(message.error.data ?? {})}`));
        } else {
          resolve(message.result);
        }
        return;
      }
      if (message.method) {
        const list = this.handlers.get(message.method) || [];
        for (const handler of list) {
          try {
            handler(message.params || {}, message);
          } catch (err) {
            console.error('[cdp] 事件处理器异常：', err);
          }
        }
      }
    });

    ws.addEventListener('close', () => {
      this.closed = true;
      for (const { reject } of this.pending.values()) reject(new Error('CDP WebSocket 已关闭'));
      this.pending.clear();
    });
  }

  static async connect(webSocketDebuggerUrl) {
    const ws = new WebSocket(webSocketDebuggerUrl);
    await new Promise((resolve, reject) => {
      ws.addEventListener('open', () => resolve(), { once: true });
      ws.addEventListener('error', (event) => reject(new Error(`CDP WebSocket 连接失败: ${event.message || 'unknown'}`)), { once: true });
    });
    return new CDPSession(ws);
  }

  send(method, params = {}) {
    const id = (this.nextId += 1);
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  on(method, handler) {
    if (!this.handlers.has(method)) this.handlers.set(method, []);
    this.handlers.get(method).push(handler);
  }

  async close() {
    if (this.closed) return;
    try {
      this.ws.close();
    } catch {
      /* ignore */
    }
  }
}
