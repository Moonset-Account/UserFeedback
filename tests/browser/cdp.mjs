/**
 * 极简 Chrome DevTools Protocol 客户端 + 本地服务器/浏览器启动器。
 * 零第三方依赖：使用 Node 24 内置 fetch / WebSocket / child_process。
 * 仅用于本机合成数据的前端功能与性能核验。
 */

import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const BROWSER_TEST_DIR = path.dirname(fileURLToPath(import.meta.url));
const BROWSER_ARTIFACTS = path.join(BROWSER_TEST_DIR, 'artifacts');

export const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export const CHROME_CANDIDATES = [
  process.env.CHROME_BIN,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
];

export function findChrome() {
  return CHROME_CANDIDATES.find((candidate) => candidate && existsSync(candidate)) || null;
}

async function waitForHttp(url, timeoutMs = 10000) {
  const deadline = Date.now() + timeoutMs;
  let lastError;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url);
      if (response.ok || response.status === 404) return response;
    } catch (error) {
      lastError = error;
    }
    await sleep(120);
  }
  throw new Error(`等待本地服务就绪超时: ${url} (${String(lastError)})`);
}

/** 启动被测服务器：api = 合成后端（静态+API+台账）；static = 纯静态服务器。 */
export async function startServer(mode, { root, port }) {
  let proc;
  let base;
  let readyUrl;
  if (mode === 'api') {
    proc = spawn(
      'python3',
      [path.join(root, 'server', 'mock_server.py'), '--host', '127.0.0.1', '--port', String(port)],
      {
        cwd: root,
        stdio: ['ignore', 'pipe', 'pipe'],
        env: { ...process.env, PLATE_REQUEST_LOG: path.join(BROWSER_ARTIFACTS, `server-requests-${port}.log`) },
      },
    );
    proc.stderr.on('data', (chunk) => {
      process.stderr.write(`[mock-server:${port}] ${chunk}`);
    });
    proc.stdout.on('data', (chunk) => {
      if (process.env.E2E_VERBOSE) process.stdout.write(`[mock-server] ${chunk}`);
    });
    base = `http://127.0.0.1:${port}`;
    readyUrl = `${base}/api/v1/health`;
  } else if (mode === 'static') {
    proc = spawn(
      'python3',
      ['-m', 'http.server', String(port), '--bind', '127.0.0.1', '--directory', root],
      { cwd: root, stdio: ['ignore', 'ignore', 'pipe'] },
    );
    proc.stderr.on('data', (chunk) => {
      if (process.env.E2E_VERBOSE) process.stderr.write(`[static-server] ${chunk}`);
    });
    base = `http://127.0.0.1:${port}`;
    readyUrl = `${base}/index.html`;
  } else {
    throw new Error(`未知服务器模式: ${mode}`);
  }

  await waitForHttp(readyUrl);
  return {
    mode,
    base,
    proc,
    async stop() {
      if (!proc.killed) proc.kill('SIGTERM');
      await sleep(150);
    },
  };
}

export class CDPClient {
  constructor(ws) {
    this.ws = ws;
    this.nextId = 0;
    this.pending = new Map();
    this.handlers = new Map();
    ws.addEventListener('message', (event) => {
      const raw = typeof event.data === 'string' ? event.data : Buffer.from(event.data).toString();
      const message = JSON.parse(raw);
      if (message.id) {
        const pending = this.pending.get(message.id);
        if (!pending) return;
        this.pending.delete(message.id);
        if (message.error) pending.reject(new Error(`CDP ${message.method ?? ''} error: ${JSON.stringify(message.error)}`));
        else pending.resolve(message.result);
      } else if (message.method) {
        for (const handler of this.handlers.get(message.method) ?? []) {
          try {
            handler(message.params);
          } catch (error) {
            console.error('CDP event handler error:', error);
          }
        }
      }
    });
    ws.addEventListener('close', () => {
      for (const { reject } of this.pending.values()) reject(new Error('CDP WebSocket closed'));
      this.pending.clear();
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

  send(method, params = {}) {
    const id = ++this.nextId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  on(method, handler) {
    if (!this.handlers.has(method)) this.handlers.set(method, []);
    this.handlers.get(method).push(handler);
  }

  close() {
    try {
      this.ws.close();
    } catch {
      /* ignore */
    }
  }
}

/** 启动无头 Chrome 并连接到首个 page target 的 CDP 会话（带一次重试）。 */
export async function launchChromePage({ chromeBin }) {
  if (!chromeBin) throw new Error('未找到 Chrome/Chromium，可用 CHROME_BIN 指定');

  let lastError = null;
  for (let attempt = 1; attempt <= 2; attempt += 1) {
    try {
      return await launchChromeOnce({ chromeBin, attempt });
    } catch (error) {
      lastError = error;
      console.warn(`[cdp] Chrome 第 ${attempt} 次启动失败：${error.message.split('\n')[0]}`);
      await sleep(800);
    }
  }
  throw lastError;
}

async function launchChromeOnce({ chromeBin, attempt }) {
  const userDataDir = mkdtempSync(path.join(tmpdir(), `plate-atlas-e2e-${attempt}-`));
  const chromeArgs = [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--remote-allow-origins=*',
    '--remote-debugging-port=0',
    `--user-data-dir=${userDataDir}`,
    'about:blank',
  ];
  const proc = spawn(chromeBin, chromeArgs, { stdio: ['ignore', 'pipe', 'pipe'] });
  let stderr = '';
  let exited = false;
  proc.stderr.on('data', (chunk) => {
    stderr += chunk.toString();
  });
  proc.on('exit', () => {
    exited = true;
  });

  const deadline = Date.now() + 15000;
  let debugPort = null;
  while (Date.now() < deadline && !debugPort) {
    const activePortFile = path.join(userDataDir, 'DevToolsActivePort');
    if (existsSync(activePortFile)) {
      const lines = readFileSync(activePortFile, 'utf-8').trim().split(/\r?\n/);
      if (lines[0]) debugPort = lines[0];
    }
    if (!debugPort) {
      const match = stderr.match(/DevTools listening on ws:\/\/127\.0\.0\.1:(\d+)/);
      if (match) debugPort = match[1];
    }
    // Chrome 致命启动错误退出时提前结束等待。
    if (exited) break;
    await sleep(120);
  }
  if (!debugPort) {
    proc.kill('SIGKILL');
    throw new Error(`Chrome 调试端口未就绪（attempt ${attempt}）。stderr: ${stderr.slice(-800)}`);
  }

  let pageWsUrl = null;
  const listDeadline = Date.now() + 10000;
  while (Date.now() < listDeadline && !pageWsUrl) {
    try {
      const response = await fetch(`http://127.0.0.1:${debugPort}/json/list`);
      const targets = await response.json();
      const page = targets.find((target) => target.type === 'page' && target.webSocketDebuggerUrl);
      if (page) pageWsUrl = page.webSocketDebuggerUrl;
    } catch {
      /* 端口刚起，稍后重试 */
    }
    await sleep(120);
  }
  if (!pageWsUrl) {
    proc.kill('SIGKILL');
    throw new Error('未找到 Chrome page target');
  }

  const cdp = await CDPClient.connect(pageWsUrl);
  // 固定桌面视口，确保双栏布局与截图稳定（默认 headless 视口仅 800px 会触发响应式单栏）。
  await cdp.send('Emulation.setDeviceMetricsOverride', {
    width: 1440,
    height: 900,
    deviceScaleFactor: 1,
    mobile: false,
  });
  return {
    cdp,
    proc,
    userDataDir,
    async close() {
      cdp.close();
      if (!proc.killed) proc.kill('SIGTERM');
      await sleep(120);
      if (!proc.killed) proc.kill('SIGKILL');
    },
  };
}
