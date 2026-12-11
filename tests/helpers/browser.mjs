// 测试辅助：起本地静态服务 + 无头 Chrome，经 CDP 驱动页面。
// 只用 127.0.0.1，不向外发请求。
import { spawn } from 'node:child_process';
import http from 'node:http';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createStaticServer } from '../../src/server.js';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');

export const CHROME_CANDIDATES = [
  process.env.CHROME_PATH,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
].filter(Boolean);

export function findChrome() {
  for (const candidate of CHROME_CANDIDATES) {
    try {
      if (fs.statSync(candidate).isFile()) return candidate;
    } catch {
      // 继续找下一个
    }
  }
  return null;
}

export async function startStaticServer() {
  const server = createStaticServer(ROOT);
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const { port } = server.address();
  return {
    origin: `http://127.0.0.1:${port}`,
    close: () => new Promise((resolve) => server.close(resolve)),
  };
}

function getJSON(port, p) {
  return new Promise((resolve, reject) => {
    http.get({ host: '127.0.0.1', port, path: p }, (res) => {
      let d = '';
      res.on('data', (c) => { d += c; });
      res.on('end', () => {
        try { resolve(JSON.parse(d)); } catch (e) { reject(e); }
      });
    }).on('error', reject);
  });
}

async function waitFor(fn, { timeout = 25000, interval = 120 } = {}) {
  const start = Date.now();
  for (;;) {
    try {
      return await fn();
    } catch (err) {
      if (Date.now() - start > timeout) throw err;
      await new Promise((r) => setTimeout(r, interval));
    }
  }
}

export async function launchChrome() {
  const executable = findChrome();
  if (!executable) throw new Error('未找到 Chrome/Chromium；设置 CHROME_PATH 指向可执行文件');
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'publish-desk-cdp-'));
  const child = spawn(executable, [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-component-update',
    '--disable-sync',
    '--metrics-recording-only',
    '--mute-audio',
    `--user-data-dir=${profile}`,
    '--remote-debugging-port=0',
    '--window-size=1280,1000',
    'about:blank',
  ], { stdio: ['ignore', 'ignore', 'pipe'] });

  let stderr = '';
  child.stderr.on('data', (d) => { stderr += d; });

  const wsUrl = await waitFor(() => {
    const m = stderr.match(/DevTools listening on (ws:\/\/\S+)/);
    if (!m) throw new Error(`等待 DevTools 端点超时；stderr: ${stderr.slice(-300)}`);
    return m[1];
  });

  const port = Number(new URL(wsUrl).port);
  const targets = await waitFor(async () => {
    const list = await getJSON(port, '/json/list');
    if (!list.some((t) => t.type === 'page')) throw new Error('还没有 page target');
    return list;
  });
  const page = targets.find((t) => t.type === 'page');

  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.onopen = resolve;
    ws.onerror = (e) => reject(new Error(`CDP 连接失败: ${e.message || e}`));
  });

  let nextId = 0;
  const pending = new Map();
  const listeners = new Map();
  ws.onmessage = (ev) => {
    const msg = JSON.parse(typeof ev.data === 'string' ? ev.data : Buffer.from(ev.data).toString('utf8'));
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) reject(new Error(`${msg.error.message} (${JSON.stringify(msg.error.data ?? '')})`));
      else resolve(msg.result);
      return;
    }
    if (msg.method && listeners.has(msg.method)) {
      for (const fn of listeners.get(msg.method)) fn(msg.params);
    }
  };

  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++nextId;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });

  const consoleLines = [];
  const pageErrors = [];
  listeners.set('Runtime.consoleAPICalled', [(params) => {
    if (params.type === 'error') {
      consoleLines.push(params.args.map((a) => a.value ?? a.description ?? '').join(' '));
    }
  }]);
  listeners.set('Runtime.exceptionThrown', [(params) => {
    pageErrors.push(params.exceptionDetails?.exception?.description || params.exceptionDetails?.text || 'unknown');
  }]);

  await send('Runtime.enable');
  await send('Page.enable');

  async function goto(url) {
    const loaded = new Promise((resolve) => {
      const fn = () => resolve();
      const set = listeners.get('Page.loadEventFired') || [];
      set.push(fn);
      listeners.set('Page.loadEventFired', set);
    });
    await send('Page.navigate', { url });
    await loaded;
    // 等页面脚本站稳（boot 完成）。
    await waitFor(async () => {
      const r = await evaluate('typeof window.__publishDesk !== "undefined"');
      if (r !== true) throw new Error('页面尚未就绪');
      return true;
    });
  }

  async function evaluate(expression) {
    const result = await send('Runtime.evaluate', {
      expression,
      awaitPromise: true,
      returnByValue: true,
      userGesture: true,
    });
    if (result.exceptionDetails) {
      throw new Error(`页面求值异常: ${result.exceptionDetails.exception?.description || result.exceptionDetails.text}`);
    }
    return result.result.value;
  }

  async function close() {
    try { ws.close(); } catch { /* ignore */ }
    child.kill('SIGKILL');
    await new Promise((resolve) => {
      if (child.exitCode !== null) resolve();
      else child.on('close', resolve);
    });
    fs.rmSync(profile, { recursive: true, force: true });
  }

  function on(method, fn) {
    const set = listeners.get(method) || [];
    set.push(fn);
    listeners.set(method, set);
  }

  return { send, evaluate, goto, close, on, consoleLines, pageErrors, port };
}
