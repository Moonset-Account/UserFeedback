/* 最小 CDP 客户端：用 Node 内置 WebSocket 驱动本机 headless Chrome。
 * 不联网安装依赖；Chrome 以 --remote-debugging-port 启动于 127.0.0.1。 */
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { setTimeout as delay } from 'node:timers/promises';
import { mkdtemp } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

export const CHROME_CANDIDATES = [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary',
];

export function findChrome() {
  for (const p of CHROME_CANDIDATES) if (existsSync(p)) return p;
  throw new Error('未找到本地 Chrome/Chromium，请安装或设置 CHROME_PATH');
}

function pickPort() {
  return 9400 + Math.floor(Math.random() * 400);
}

export async function launchChrome({ chromePath = process.env.CHROME_PATH, port = pickPort(), extraArgs = [] } = {}) {
  const exe = chromePath || findChrome();
  const userDataDir = await mkdtemp(join(tmpdir(), 'calib-chrome-'));
  const args = [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-background-networking',
    '--disable-sync',
    '--disable-component-update',
    '--disable-default-apps',
    '--disable-extensions',
    '--disable-features=Translate',
    '--no-proxy-server',
    '--disable-background-timer-throttling',
    '--disable-renderer-backgrounding',
    '--hide-scrollbars', // 让元素坐标与滚轮/滚动条无关，测试稳定
    '--force-device-scale-factor=1',
    `--user-data-dir=${userDataDir}`,
    `--remote-debugging-port=${port}`,
    ...extraArgs,
    'about:blank',
  ];
  const child = spawn(exe, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  let log = '';
  child.stdout.on('data', (d) => { log += d; });
  child.stderr.on('data', (d) => { log += d; });

  // 等待调试端点就绪
  const base = `http://127.0.0.1:${port}`;
  let version = null;
  for (let i = 0; i < 120; i++) {
    try {
      const r = await fetch(`${base}/json/version`, { signal: AbortSignal.timeout(500) });
      if (r.ok) { version = await r.json(); break; }
    } catch { /* retry */ }
    await delay(50);
  }
  if (!version) {
    child.kill('SIGKILL');
    throw new Error(`Chrome 调试端点未就绪\n${log.slice(-1200)}`);
  }
  return {
    child,
    port,
    base,
    version,
    userDataDir,
    async close() {
      try { await fetch(`${base}/json/close`, { method: 'GET' }).catch(() => {}); } catch { /* ignore */ }
      child.kill('SIGTERM');
      await delay(80);
      if (!child.killed) child.kill('SIGKILL');
    },
  };
}

export class CDP {
  constructor(ws) {
    this.ws = ws;
    this.id = 0;
    this.pending = new Map();
    this.handlers = new Map();
    ws.addEventListener('message', (ev) => this.#onMessage(ev.data));
    ws.addEventListener('close', () => {
      for (const { reject } of this.pending.values()) reject(new Error('CDP 连接已关闭'));
      this.pending.clear();
    });
  }

  static async attach(wsUrl) {
    const ws = new WebSocket(wsUrl);
    await new Promise((resolve, reject) => {
      ws.addEventListener('open', resolve, { once: true });
      ws.addEventListener('error', (e) => reject(new Error('WebSocket 连接失败: ' + (e.message || 'unknown'))), { once: true });
    });
    return new CDP(ws);
  }

  #onMessage(raw) {
    const msg = JSON.parse(raw);
    if (msg.id && this.pending.has(msg.id)) {
      const { resolve, reject } = this.pending.get(msg.id);
      this.pending.delete(msg.id);
      if (msg.error) reject(new Error(`${msg.error.message} (${msg.error.code})`));
      else resolve(msg.result);
      return;
    }
    if (msg.method && this.handlers.has(msg.method)) {
      for (const fn of this.handlers.get(msg.method)) fn(msg.params);
    }
  }

  on(method, fn) {
    if (!this.handlers.has(method)) this.handlers.set(method, new Set());
    this.handlers.get(method).add(fn);
    return () => this.handlers.get(method)?.delete(fn);
  }

  send(method, params = {}, timeoutMs = 15000) {
    const id = ++this.id;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`CDP 超时: ${method}`));
      }, timeoutMs);
      this.pending.set(id, {
        resolve: (v) => { clearTimeout(timer); resolve(v); },
        reject: (e) => { clearTimeout(timer); reject(e); },
      });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  close() { try { this.ws.close(); } catch { /* ignore */ } }
}

export async function newPage(browser, url) {
  // 通过 /json/new 打开一个标签页
  const r = await fetch(`${browser.base}/json/new?${encodeURIComponent(url)}`, { method: 'PUT' });
  if (!r.ok) throw new Error('无法创建标签页: ' + r.status);
  const target = await r.json();
  const cdp = await CDP.attach(target.webSocketDebuggerUrl);
  await cdp.send('Page.enable');
  await cdp.send('Runtime.enable');
  await cdp.send('DOM.enable');
  await waitForLoad(cdp);
  return { cdp, target };
}

export async function waitForLoad(cdp, timeoutMs = 15000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const { result } = await cdp.send('Runtime.evaluate', {
      expression: 'document.readyState',
      returnByValue: true,
    });
    if (result.value === 'complete') {
      // 再等一个宏任务，确保 defer 脚本已执行
      await cdp.send('Runtime.evaluate', { expression: 'new Promise(r=>setTimeout(r,60))', awaitPromise: true });
      return;
    }
    await delay(40);
  }
  throw new Error('页面加载超时');
}

export async function evaluate(cdp, expression, { awaitPromise = false, returnByValue = true } = {}) {
  const res = await cdp.send('Runtime.evaluate', {
    expression,
    awaitPromise,
    returnByValue,
    userGesture: true,
  });
  if (res.exceptionDetails) {
    const d = res.exceptionDetails;
    throw new Error('页面异常: ' + (d.exception?.description || d.text));
  }
  return res.result.value;
}

export async function setViewport(cdp, width, height, dsf = 1) {
  await cdp.send('Emulation.setDeviceMetricsOverride', {
    width, height, deviceScaleFactor: dsf, mobile: false,
    screenWidth: width, screenHeight: height,
  });
}

/** 在指定视口坐标派发真实鼠标事件（CDP Input 域）。 */
export async function mouseClick(cdp, x, y) {
  await cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y, button: 'none' });
  await cdp.send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
  await cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
}

export async function mouseWheel(cdp, x, y, deltaY, deltaX = 0) {
  await cdp.send('Input.dispatchMouseEvent', {
    type: 'mouseWheel', x, y, deltaX, deltaY,
  });
}

export async function keyPress(cdp, key, code, windowsVirtualKeyCode) {
  await cdp.send('Input.dispatchKeyEvent', { type: 'keyDown', key, code, windowsVirtualKeyCode });
  await cdp.send('Input.dispatchKeyEvent', { type: 'keyUp', key, code, windowsVirtualKeyCode });
}
