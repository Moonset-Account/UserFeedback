// 极简 Chrome DevTools Protocol 客户端（仅用 Node 内置 WebSocket/fetch/child_process）。
// 不依赖 puppeteer/playwright，不联网安装任何东西；驱动本机已安装的 Google Chrome/Chromium。
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import net from 'node:net';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
export const WORKSPACE_ROOT = path.resolve(here, '..');

export function findChromeBinary() {
  const candidates = [
    process.env.CHROME_BIN,
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
  ].filter(Boolean);
  for (const candidate of candidates) {
    try {
      if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) return candidate;
    } catch { /* ignore */ }
  }
  return null;
}

export function getFreePort(host = '127.0.0.1') {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.on('error', reject);
    server.listen(0, host, () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
  });
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitForDevTools(port, timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs;
  let lastError = null;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/json/version`);
      if (res.ok) return await res.json();
    } catch (err) {
      lastError = err;
    }
    await sleep(200);
  }
  throw new Error(`Chrome DevTools 端点等待超时: ${lastError?.message || 'unknown'}`);
}

export class CdpConnection {
  constructor(wsUrl) {
    this.wsUrl = wsUrl;
    this.ws = null;
    this.nextId = 1;
    this.pending = new Map();
    this.eventListeners = new Set();
  }

  async connect() {
    this.ws = new WebSocket(this.wsUrl);
    await new Promise((resolve, reject) => {
      this.ws.addEventListener('open', resolve, { once: true });
      this.ws.addEventListener('error', () => reject(new Error('CDP WebSocket 连接失败')), { once: true });
    });
    this.ws.addEventListener('message', (event) => {
      let msg;
      try { msg = JSON.parse(event.data); } catch { return; }
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(`CDP ${msg.method || ''} 错误: ${JSON.stringify(msg.error)}`));
        else resolve(msg.result);
      } else if (msg.method) {
        for (const listener of this.eventListeners) {
          try { listener(msg); } catch { /* listener 异常不影响连接 */ }
        }
      }
    });
  }

  send(method, params = {}, sessionId) {
    const id = this.nextId += 1;
    const envelope = { id, method, params };
    if (sessionId) envelope.sessionId = sessionId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify(envelope));
    });
  }

  onEvent(listener) {
    this.eventListeners.add(listener);
    return () => this.eventListeners.delete(listener);
  }

  close() {
    try { this.ws?.close(); } catch { /* ignore */ }
  }
}

export async function launchChrome({ profileDir, headless = true } = {}) {
  const binary = findChromeBinary();
  if (!binary) {
    throw new Error('未找到 Chrome/Chromium；可设置环境变量 CHROME_BIN 指向浏览器可执行文件');
  }
  fs.mkdirSync(profileDir || path.join(WORKSPACE_ROOT, '.run', 'chrome-profile'), { recursive: true });
  const debugPort = await getFreePort();
  const args = [
    headless ? '--headless=new' : '--headless=old',
    '--no-sandbox',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-default-apps',
    '--disable-sync',
    '--metrics-recording-only',
    '--no-pings',
    `--remote-debugging-port=${debugPort}`,
    '--remote-allow-origins=*',
    `--user-data-dir=${profileDir || path.join(WORKSPACE_ROOT, '.run', 'chrome-profile')}`,
    '--window-size=1280,900',
    'about:blank',
  ];
  const proc = spawn(binary, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  let stderrTail = '';
  let chromeExitCode = null;
  proc.stderr.on('data', (chunk) => {
    stderrTail = (stderrTail + chunk.toString()).slice(-4000);
  });
  proc.on('exit', (code) => { chromeExitCode = code; });

  let version;
  try {
    version = await waitForDevTools(debugPort);
  } catch (err) {
    try { proc.kill('SIGKILL'); } catch { /* ignore */ }
    throw new Error(`${err.message}\nChrome stderr 尾部:\n${stderrTail || '(无)'}`);
  }
  const cdp = new CdpConnection(version.webSocketDebuggerUrl);
  await cdp.connect();

  const chromeState = {
    binary,
    debugPort,
    proc,
    version: version.Browser,
    exitCode: () => chromeExitCode,
    stderrTail: () => stderrTail,
    closed: false,
    async close() {
      if (this.closed) return;
      this.closed = true;
      try { await cdp.send('Browser.close'); } catch { /* 进程可能已退出 */ }
      await sleep(300);
      try {
        if (!proc.killed) proc.kill('SIGTERM');
        await sleep(500);
        if (proc.exitCode === null && !proc.killed) proc.kill('SIGKILL');
      } catch { /* 进程已不存在 */ }
      cdp.close();
    },
  };
  return chromeState;
}

// 在浏览器连接上新建一个页面 target，返回带会话的 Page 辅助对象。
export async function openPage(chrome, { url = 'about:blank' } = {}) {
  const cdp = new CdpConnection(
    (await (await fetch(`http://127.0.0.1:${chrome.debugPort}/json/version`)).json()).webSocketDebuggerUrl,
  );
  await cdp.connect();

  const { targetId } = await cdp.send('Target.createTarget', { url });
  const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true });
  await cdp.send('Page.enable', {}, sessionId);
  await cdp.send('Runtime.enable', {}, sessionId);
  await cdp.send('Log.enable', {}, sessionId);
  await cdp.send('Network.enable', {}, sessionId);
  await cdp.send('Network.setCacheDisabled', { cacheDisabled: true }, sessionId);

  const issues = [];
  const offEvent = cdp.onEvent((msg) => {
    if (msg.sessionId !== sessionId) return;
    if (msg.method === 'Runtime.exceptionThrown') {
      const d = msg.params.exceptionDetails;
      issues.push({ kind: 'exception', text: d?.text, detail: d?.exception?.description || '' });
    } else if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') {
      issues.push({ kind: 'console-error', text: msg.params.args?.map((a) => a.value || a.description || a.type).join(' ') });
    } else if (msg.method === 'Log.entryAdded' && msg.params.entry?.level === 'error') {
      issues.push({ kind: 'log-error', text: `${msg.params.entry.source}: ${msg.params.entry.text}` });
    }
  });

  let loadWaiters = [];
  const offLoad = cdp.onEvent((msg) => {
    if (msg.sessionId === sessionId && msg.method === 'Page.loadEventFired') {
      for (const w of loadWaiters) w();
      loadWaiters = [];
    }
  });

  const page = {
    targetId,
    sessionId,
    issues,
    async navigate(targetUrl, { timeoutMs = 20000 } = {}) {
      const loaded = new Promise((resolve) => loadWaiters.push(resolve));
      const timeout = new Promise((resolve) => setTimeout(resolve, timeoutMs));
      await cdp.send('Page.navigate', { url: targetUrl }, sessionId);
      await Promise.race([loaded, timeout]);
      // 给 defer 脚本与首轮微任务一点稳定时间。
      await sleep(150);
    },
    async evaluate(expression, { awaitPromise = false } = {}) {
      const result = await cdp.send('Runtime.evaluate', {
        expression,
        awaitPromise,
        returnByValue: true,
      }, sessionId);
      if (result.exceptionDetails) {
        const d = result.exceptionDetails;
        throw new Error(`页面 JS 异常: ${d.text} ${d.exception?.description || ''}`);
      }
      return result.result?.value;
    },
    async waitForExpression(expression, { timeoutMs = 20000, intervalMs = 100 } = {}) {
      const deadline = Date.now() + timeoutMs;
      let last;
      while (Date.now() < deadline) {
        last = await this.evaluate(expression);
        if (last) return last;
        await sleep(intervalMs);
      }
      throw new Error(`等待表达式超时: ${expression}（最后值=${JSON.stringify(last)}）`);
    },
    async screenshot(filePath) {
      const { data } = await cdp.send('Page.captureScreenshot', { format: 'png' }, sessionId);
      fs.mkdirSync(path.dirname(filePath), { recursive: true });
      fs.writeFileSync(filePath, Buffer.from(data, 'base64'));
    },
    async close() {
      offEvent();
      offLoad();
      try { await cdp.send('Target.closeTarget', { targetId }); } catch { /* ignore */ }
      cdp.close();
    },
  };
  return page;
}
