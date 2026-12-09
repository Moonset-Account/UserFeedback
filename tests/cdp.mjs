// Minimal Chrome DevTools Protocol client built only on Node built-ins
// (global WebSocket / fetch / child_process). Target runtime: Node >= 22,
// this workspace ships Node v24. No npm install and no network access needed.
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

export const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export function findChromeBinary() {
  if (process.env.CHROME_BIN && fs.existsSync(process.env.CHROME_BIN)) {
    return process.env.CHROME_BIN;
  }
  const candidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/opt/google/chrome/chrome',
  ];
  return candidates.find((bin) => fs.existsSync(bin)) || null;
}

async function fetchJson(url) {
  const response = await fetch(url, { headers: { Accept: 'application/json' } });
  if (!response.ok) {
    throw new Error('DevTools HTTP ' + response.status + ' for ' + url);
  }
  return response.json();
}

// Connect to a page-level webSocketDebuggerUrl and return a tiny CDP facade.
export function connectCdp(webSocketDebuggerUrl) {
  const ws = new WebSocket(webSocketDebuggerUrl);
  let nextId = 1;
  const pending = new Map();
  const handlers = new Set();

  const ready = new Promise((resolve, reject) => {
    ws.addEventListener('open', () => resolve());
    ws.addEventListener('error', () => reject(new Error('CDP WebSocket 连接失败: ' + webSocketDebuggerUrl)));
  });

  ws.addEventListener('message', (event) => {
    const raw = typeof event.data === 'string' ? event.data : Buffer.from(event.data).toString('utf8');
    let message;
    try {
      message = JSON.parse(raw);
    } catch {
      return;
    }
    if (message.id !== undefined && pending.has(message.id)) {
      const entry = pending.get(message.id);
      pending.delete(message.id);
      if (message.error) {
        entry.reject(new Error('CDP ' + (message.method || '') + ' 错误: ' + JSON.stringify(message.error)));
      } else {
        entry.resolve(message.result || {});
      }
      return;
    }
    if (message.method) {
      for (const handler of Array.from(handlers)) {
        try {
          handler(message.method, message.params || {});
        } catch {
          /* listener errors must not break the socket */
        }
      }
    }
  });

  function send(method, params = {}) {
    const id = nextId++;
    const call = new Promise((resolve, reject) => {
      pending.set(id, { resolve, reject });
    });
    return ready.then(() => {
      ws.send(JSON.stringify({ id, method, params }));
      return call;
    });
  }

  function on(method, handler) {
    const wrapped = (actualMethod, params) => {
      if (actualMethod === method) {
        handler(params);
      }
    };
    handlers.add(wrapped);
    return () => handlers.delete(wrapped);
  }

  function close() {
    try {
      ws.close();
    } catch {
      /* noop */
    }
  }

  return { send, on, close, ready };
}

// Launch a headless Chrome with an ephemeral user-data-dir and a random
// debugging port (--remote-debugging-port=0 -> DevToolsActivePort file).
export async function launchChrome() {
  const binary = findChromeBinary();
  if (!binary) {
    throw new Error('未找到 Chrome/Chromium 可执行文件；可设置 CHROME_BIN 指向浏览器。');
  }

  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'segment-cdp-'));
  const args = [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--no-sandbox',
    '--remote-debugging-port=0',
    '--user-data-dir=' + userDataDir,
    'about:blank',
  ];
  const proc = spawn(binary, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  let stderrTail = '';
  proc.stderr.on('data', (chunk) => {
    stderrTail = (stderrTail + chunk.toString('utf8')).slice(-4000);
  });

  const portFile = path.join(userDataDir, 'DevToolsActivePort');
  let port = null;
  for (let i = 0; i < 150; i += 1) {
    if (fs.existsSync(portFile)) {
      const text = fs.readFileSync(portFile, 'utf8').trim();
      const firstLine = text.split(/\r?\n/)[0];
      const parsed = Number(firstLine);
      if (Number.isInteger(parsed) && parsed > 0) {
        port = parsed;
        break;
      }
    }
    if (proc.exitCode !== null) {
      throw new Error('Chrome 进程提前退出 code=' + proc.exitCode + '\n' + stderrTail);
    }
    await sleep(100);
  }
  if (!port) {
    proc.kill('SIGKILL');
    throw new Error('等待 DevToolsActivePort 超时。\n' + stderrTail);
  }

  let version = null;
  for (let i = 0; i < 60; i += 1) {
    try {
      version = await fetchJson('http://127.0.0.1:' + port + '/json/version');
      break;
    } catch {
      await sleep(100);
    }
  }
  if (!version) {
    proc.kill('SIGKILL');
    throw new Error('DevTools /json/version 在超时时间内不可达。\n' + stderrTail);
  }

  let targets = [];
  for (let i = 0; i < 60; i += 1) {
    try {
      targets = await fetchJson('http://127.0.0.1:' + port + '/json');
      if (Array.isArray(targets) && targets.length) {
        break;
      }
    } catch {
      /* retry */
    }
    await sleep(100);
  }
  const pageTarget =
    targets.find((target) => target.type === 'page' && target.webSocketDebuggerUrl) ||
    targets.find((target) => target.webSocketDebuggerUrl);
  if (!pageTarget) {
    proc.kill('SIGKILL');
    throw new Error('DevTools 目标列表中没有可用页面。\n' + JSON.stringify(targets).slice(0, 1000));
  }

  const cdp = connectCdp(pageTarget.webSocketDebuggerUrl);
  await cdp.ready;

  const close = async () => {
    cdp.close();
    try {
      proc.kill('SIGTERM');
    } catch {
      /* noop */
    }
    await sleep(250);
    if (proc.exitCode === null) {
      try {
        proc.kill('SIGKILL');
      } catch {
        /* noop */
      }
    }
    try {
      fs.rmSync(userDataDir, { recursive: true, force: true });
    } catch {
      /* temp dir cleanup is best effort */
    }
  };

  return { cdp, close, port, binary, browserVersion: version.Browser || '' };
}
