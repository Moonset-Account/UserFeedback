/* 极简 CDP 客户端：仅用 Node 内置 WebSocket，驱动本机 Chrome 无头实例。
 * 不依赖 npm 包、不联网；Chrome 只访问 127.0.0.1 上的本地演示服务。
 */
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import fsp from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';

const CANDIDATES = [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/Applications/Brave Browser.app/Contents/MacOS/Brave Browser',
];

export function findChrome() {
  for (const c of CANDIDATES) {
    try { if (fs.statSync(c).isFile()) return c; } catch (e) { /* 继续 */ }
  }
  return null;
}

export async function launchChrome(options = {}) {
  const bin = options.bin || findChrome();
  if (!bin) throw new Error('未找到本机 Chrome/Chromium，浏览器端到端测试跳过');
  const userDataDir = await fsp.mkdtemp(path.join(os.tmpdir(), 'paste-chrome-'));
  const args = [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-component-update',
    '--disable-sync',
    '--disable-default-apps',
    '--disable-features=Translate,MediaRouter,OptimizationHints',
    '--metrics-recording-only',
    '--mute-audio',
    '--no-pings',
    '--password-store=basic',
    '--use-mock-keychain',
    '--user-data-dir=' + userDataDir,
    '--remote-debugging-port=0',
    'about:blank',
  ];
  const child = spawn(bin, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  let stderr = '';
  child.stderr.on('data', (d) => { stderr += d.toString(); });

  const portFile = path.join(userDataDir, 'DevToolsActivePort');
  const deadline = Date.now() + 20000;
  let port = null;
  while (Date.now() < deadline) {
    if (fs.existsSync(portFile)) {
      const text = await fsp.readFile(portFile, 'utf8');
      const first = text.split('\n')[0].trim();
      if (first) { port = Number(first); break; }
    }
    await new Promise((r) => setTimeout(r, 100));
    if (child.exitCode !== null) throw new Error('Chrome 提前退出：' + stderr.slice(-2000));
  }
  if (!port) throw new Error('Chrome 未在 20 秒内开启调试端口');

  const version = await fetchJson(`http://127.0.0.1:${port}/json/version`);
  const list = await fetchJson(`http://127.0.0.1:${port}/json/list`);
  const page = list.find((t) => t.type === 'page');
  if (!page) throw new Error('没有可用的页面目标');

  const cdp = await connect(page.webSocketDebuggerUrl);

  return {
    cdp,
    port,
    browserVersion: version.Browser,
    async close() {
      try { cdp.close(); } catch (e) { /* ignore */ }
      child.kill('SIGTERM');
      await new Promise((r) => setTimeout(r, 300));
      if (child.exitCode === null) child.kill('SIGKILL');
      await fsp.rm(userDataDir, { recursive: true, force: true }).catch(() => {});
    },
  };
}

async function fetchJson(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error('CDP HTTP ' + res.status);
  return res.json();
}

export function connect(wsUrl) {
  const ws = new WebSocket(wsUrl);
  let nextId = 1;
  const pending = new Map();
  const listeners = new Set();
  const opened = new Promise((resolve, reject) => {
    ws.addEventListener('open', () => resolve(), { once: true });
    ws.addEventListener('error', (e) => reject(new Error('WebSocket 错误')), { once: true });
  });

  ws.addEventListener('message', (msg) => {
    let data;
    try { data = JSON.parse(msg.data); } catch (e) { return; }
    if (data.id && pending.has(data.id)) {
      const { resolve, reject } = pending.get(data.id);
      pending.delete(data.id);
      if (data.error) reject(new Error(data.error.message + ' (' + data.error.code + ')'));
      else resolve(data.result);
    } else if (data.method) {
      listeners.forEach((fn) => { try { fn(data.method, data.params); } catch (e) { /* 隔离 */ } });
    }
  });

  return {
    ready: opened,
    send(method, params) {
      return opened.then(() => new Promise((resolve, reject) => {
        const id = nextId++;
        pending.set(id, { resolve, reject });
        ws.send(JSON.stringify({ id, method, params: params || {} }));
      }));
    },
    on(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    close() { try { ws.close(); } catch (e) { /* ignore */ } },
  };
}

export async function evaluate(cdp, expression, options = {}) {
  const res = await cdp.send('Runtime.evaluate', {
    expression,
    awaitPromise: options.awaitPromise !== false,
    returnByValue: true,
    timeout: options.timeout || 30000,
  });
  if (res.exceptionDetails) {
    const d = res.exceptionDetails;
    throw new Error('页面内异常：' + (d.exception && d.exception.description || d.text));
  }
  return res.result.value;
}

export function onceEvent(cdp, method, predicate, timeoutMs = 15000) {
  return new Promise((resolve, reject) => {
    let timer = null;
    const off = cdp.on((m, p) => {
      if (m !== method) return;
      if (predicate && !predicate(p)) return;
      clearTimeout(timer);
      off();
      resolve(p);
    });
    timer = setTimeout(() => { off(); reject(new Error('等待事件超时: ' + method)); }, timeoutMs);
  });
}

export async function waitFor(cdp, expression, options = {}) {
  const timeout = options.timeout || 20000;
  const interval = options.interval || 50;
  const deadline = Date.now() + timeout;
  let last = null;
  while (Date.now() < deadline) {
    last = await evaluate(cdp, expression);
    if (last) return last;
    await new Promise((r) => setTimeout(r, interval));
  }
  throw new Error('等待条件超时：' + expression + '（最后值 ' + JSON.stringify(last) + '）');
}
