'use strict';
/*
 * 最小 Chrome DevTools Protocol 客户端（仅用 Node 内置 WebSocket/fetch，零第三方依赖）
 * 驱动本机 Chrome 无头实例，全部访问仅限 http://127.0.0.1
 */
const { spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const CHROME = process.env.CHROME ||
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';

const KEY_CODE = {
  ArrowLeft: 37, ArrowUp: 38, ArrowRight: 39, ArrowDown: 40,
};

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

class CdpSession {
  constructor(ws) {
    this.ws = ws;
    this.nextId = 1;
    this.pending = new Map();
    this.handlers = new Map();
    ws.addEventListener('message', (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        msg.error ? reject(new Error(JSON.stringify(msg.error))) : resolve(msg.result);
      } else if (msg.method) {
        (this.handlers.get(msg.method) || []).forEach((fn) => fn(msg.params));
      }
    });
  }

  on(method, fn) {
    if (!this.handlers.has(method)) this.handlers.set(method, []);
    this.handlers.get(method).push(fn);
  }

  send(method, params = {}) {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  async eval(expression) {
    const r = await this.send('Runtime.evaluate', {
      expression, returnByValue: true, awaitPromise: true,
    });
    if (r.exceptionDetails) {
      throw new Error('eval exception: ' + JSON.stringify(r.exceptionDetails.exception));
    }
    return r.result.value;
  }

  async navigate(url) {
    await new Promise((resolve, reject) => {
      const onLoaded = () => {
        this.handlers.get('Page.loadEventFired').splice(
          this.handlers.get('Page.loadEventFired').indexOf(onLoaded), 1);
        resolve();
      };
      this.on('Page.loadEventFired', onLoaded);
      this.send('Page.navigate', { url }).catch((e) => {
        const list = this.handlers.get('Page.loadEventFired');
        list.splice(list.indexOf(onLoaded), 1);
        reject(e);
      });
    });
    await sleep(50);
  }

  async press(key) {
    const base = {
      key, code: key,
      windowsVirtualKeyCode: KEY_CODE[key],
      nativeVirtualKeyCode: KEY_CODE[key],
    };
    await this.send('Input.dispatchKeyEvent', { type: 'keyDown', ...base });
    await this.send('Input.dispatchKeyEvent', { type: 'keyUp', ...base });
  }

  async clickAt(x, y) {
    const base = { x, y, button: 'left', clickCount: 1 };
    await this.send('Input.dispatchMouseEvent', { type: 'mousePressed', ...base });
    await this.send('Input.dispatchMouseEvent', { type: 'mouseReleased', ...base });
  }
}

async function launchChrome() {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'grid-cdp-'));
  const port = 0; // 让系统分配端口，再从 stderr 解析
  const args = [
    '--headless=new',
    `--remote-debugging-port=${port}`,
    `--user-data-dir=${profile}`,
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-gpu',
    '--window-size=960,720',
    'about:blank',
  ];
  const proc = spawn(CHROME, args, { stdio: ['ignore', 'pipe', 'pipe'] });

  const wsUrl = await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('chrome 启动超时')), 15000);
    const onData = (chunk) => {
      const m = String(chunk).match(/DevTools listening on (ws:\/\/[^\s]+)/);
      if (m) {
        clearTimeout(timer);
        proc.stderr.removeListener('data', onData);
        resolve(m[1]);
      }
    };
    proc.stderr.on('data', onData);
    proc.on('exit', (code) => reject(new Error('chrome 退出，code=' + code)));
  });

  const httpBase = wsUrl.replace(/^ws/, 'http').replace(/\/devtools\/browser\/.*/, '');
  const list = await (await fetch(`${httpBase}/json/list`)).json();
  const page = list.find((t) => t.type === 'page');
  if (!page) throw new Error('未找到 page target');

  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((r, rej) => {
    ws.addEventListener('open', r, { once: true });
    ws.addEventListener('error', rej, { once: true });
  });

  const cdp = new CdpSession(ws);
  await cdp.send('Page.enable');
  await cdp.send('Runtime.enable');
  await cdp.send('Network.enable');

  const networkLog = [];
  cdp.on('Network.loadingFinished', (p) => networkLog.push(p));

  cdp.close = async () => {
    try { ws.close(); } catch { /* ignore */ }
    proc.kill('SIGTERM');
    await new Promise((r) => setTimeout(r, 200));
    try { fs.rmSync(profile, { recursive: true, force: true }); } catch { /* ignore */ }
  };
  cdp.networkLog = networkLog;
  cdp.httpBase = 'http://127.0.0.1:8123';
  return cdp;
}

module.exports = { launchChrome, sleep };
