'use strict';

// 零依赖 CDP 驱动：启动本机 Chrome（headless），通过 DevTools 协议派发真实
// 指针事件、执行页面脚本、读取页面状态。只连接 127.0.0.1，不联网安装任何依赖。

const { spawn } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const DEFAULT_CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';

function chromePath() {
  return process.env.CHROME_BIN || DEFAULT_CHROME;
}

function waitForFile(file, timeoutMs = 20000) {
  const start = Date.now();
  return new Promise((resolve, reject) => {
    (function poll() {
      if (fs.existsSync(file)) return resolve();
      if (Date.now() - start > timeoutMs) return reject(new Error('等待超时：' + file));
      setTimeout(poll, 50);
    })();
  });
}

class Connection {
  constructor(ws) {
    this.ws = ws;
    this.nextId = 0;
    this.pending = new Map();
    this.listeners = new Set();
    ws.onmessage = (ev) => {
      const text = typeof ev.data === 'string' ? ev.data : Buffer.from(ev.data).toString('utf8');
      let msg;
      try { msg = JSON.parse(text); } catch (e) { return; }
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(msg.error.message + (msg.error.data ? ': ' + msg.error.data : '')));
        else resolve(msg.result);
      } else {
        for (const fn of this.listeners) fn(msg);
      }
    };
  }

  static async open(url) {
    const ws = new WebSocket(url);
    await new Promise((resolve, reject) => {
      ws.onopen = () => resolve();
      ws.onerror = () => reject(new Error('WebSocket 连接失败：' + url));
    });
    return new Connection(ws);
  }

  send(method, params = {}, sessionId) {
    const id = ++this.nextId;
    const payload = { id, method, params };
    if (sessionId) payload.sessionId = sessionId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify(payload));
    });
  }

  close() {
    try { this.ws.close(); } catch (e) { /* 忽略 */ }
  }
}

class Page {
  constructor(browser, sessionId, targetId) {
    this.browser = browser;
    this.sessionId = sessionId;
    this.targetId = targetId;
    this.loadCount = 0;
    browser.listeners.add((msg) => {
      if (msg.method === 'Page.loadEventFired' && msg.sessionId === sessionId) this.loadCount++;
    });
  }

  send(method, params) { return this.browser.send(method, params, this.sessionId); }

  async evaluate(expression) {
    const r = await this.send('Runtime.evaluate', {
      expression,
      returnByValue: true,
      awaitPromise: true,
      userGesture: true,
    });
    if (r.exceptionDetails) {
      const d = r.exceptionDetails;
      throw new Error('页面脚本异常：' + (d.exception && d.exception.description ? d.exception.description : d.text));
    }
    return r.result.value;
  }

  async waitReady(timeoutMs = 15000) {
    const start = Date.now();
    while (Date.now() - start < timeoutMs) {
      try {
        if (await this.evaluate('document.readyState') === 'complete') return;
      } catch (e) { /* 导航中，稍后重试 */ }
      await sleep(50);
    }
    throw new Error('页面加载超时');
  }

  async goto(url, { waitForLoad = true } = {}) {
    const before = this.loadCount;
    await this.send('Page.navigate', { url });
    if (waitForLoad) {
      const start = Date.now();
      while (this.loadCount === before && Date.now() - start < 10000) await sleep(25);
      await this.waitReady();
      await this.installPopProbe();
    }
    await this.waitAnimationFrames(2);
  }

  // 注入 popstate 探针：只观测真实历史导航，不改变页面逻辑。
  async installPopProbe() {
    await this.evaluate(`(function () {
      if (window.__popProbe) return true;
      window.__popProbe = true;
      window.__popSeen = false;
      window.addEventListener('popstate', function () {
        window.__popSeen = true;
        if (window.__popResolve) window.__popResolve();
      });
      return true;
    })()`);
  }

  async waitAnimationFrames(n = 1) {
    // 让浏览器完成一次渲染，再读 DOM，保证读数确实“显示过”。
    return this.evaluate(`new Promise((resolve) => {
      let left = ${n};
      (function step() {
        if (left-- <= 0) return resolve(true);
        requestAnimationFrame(step);
      })();
    })`);
  }

  async rect(selector) {
    return this.evaluate(`(function () {
      const el = document.querySelector(${JSON.stringify(selector)});
      if (!el) return null;
      const r = el.getBoundingClientRect();
      return { left: r.left, top: r.top, width: r.width, height: r.height };
    })()`);
  }

  async mouse(type, x, y, extra = {}) {
    const params = Object.assign({
      type,
      x,
      y,
      button: 'left',
      buttons: type === 'mouseMoved' || type === 'mousePressed' ? 1 : 0,
      clickCount: 1,
      pointerType: 'mouse',
    }, extra);
    await this.send('Input.dispatchMouseEvent', params);
  }

  /** 真实按下 -> 依次移动到若干 x 位置 -> 抬起。返回拖动中观察到的读数轨迹。 */
  async drag(xs, { y, settleFrames = 1, moveDelay = 0 } = {}) {
    const trace = [];
    await this.mouse('mousePressed', xs[0], y);
    for (const x of xs) {
      await this.send('Input.dispatchMouseEvent', {
        type: 'mouseMoved', x, y, button: 'left', buttons: 1, pointerType: 'mouse',
      });
      if (settleFrames > 0) await this.waitAnimationFrames(settleFrames);
      trace.push(await this.snapshot());
      if (moveDelay > 0) await sleep(moveDelay);
    }
    await this.mouse('mouseReleased', xs[xs.length - 1], y);
    await this.waitAnimationFrames(1);
    return trace;
  }

  /** 一次页面状态快照：读数文本、URL 查询、历史条数与页内状态。 */
  async snapshot() {
    return this.evaluate(`(function () {
      const readoutEl = document.getElementById('readout');
      const readout = readoutEl ? readoutEl.textContent.replace(/[^0-9-]/g, '') : null;
      const url = location.pathname + location.search;
      return {
        readout: readout === '' ? null : Number(readout),
        posParam: new URLSearchParams(location.search).get('pos'),
        search: location.search,
        href: location.href,
        historyLength: history.length,
        state: history.state,
      };
    })()`);
  }

  async goBack() {
    await this.evaluate('history.back()');
    await this.waitForHistorySettle();
  }

  async goForward() {
    await this.evaluate('history.forward()');
    await this.waitForHistorySettle();
  }

  /** 等一次真实 popstate 落地（而不是靠轮询 URL 猜测）。 */
  async waitForPopState(timeoutMs = 3000) {
    await this.evaluate(`new Promise((resolve) => {
      if (window.__popSeen) { window.__popSeen = false; return resolve(true); }
      window.__popResolve = () => {
        window.__popResolve = null;
        window.__popSeen = false;
        resolve(true);
      };
      setTimeout(() => {
        if (window.__popResolve) { window.__popResolve = null; resolve(false); }
      }, ${timeoutMs});
    })`);
    await this.waitAnimationFrames(2);
    return this.snapshot();
  }

  async back() {
    await this.evaluate(`window.__popSeen = false; history.back()`);
    return this.waitForPopState();
  }

  async forward() {
    await this.evaluate(`window.__popSeen = false; history.forward()`);
    return this.waitForPopState();
  }

  /** 真实键盘事件（走 DOM keydown，不是直接改值）。 */
  async key(key, { code, windowsVirtualKeyCode } = {}) {
    const known = {
      ArrowLeft: [37, 'ArrowLeft'], ArrowRight: [39, 'ArrowRight'],
      ArrowUp: [38, 'ArrowUp'], ArrowDown: [40, 'ArrowDown'],
      Home: [36, 'Home'], End: [35, 'End'],
    };
    const [vk, keyCode] = known[key] || [0, key];
    await this.send('Input.dispatchKeyEvent', {
      type: 'rawKeyDown', key, code: code || keyCode, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk,
    });
    await this.send('Input.dispatchKeyEvent', {
      type: 'keyUp', key, code: code || keyCode, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk,
    });
    await this.waitAnimationFrames(1);
    return this.snapshot();
  }
}

function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

async function launchChrome({ headless = true } = {}) {
  const exe = chromePath();
  if (!fs.existsSync(exe)) {
    throw new Error('找不到 Chrome 可执行文件：' + exe + '（可设置 CHROME_BIN 指定路径）');
  }
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'replay-cdp-'));
  const args = [
    '--remote-debugging-port=0',
    '--remote-allow-origins=*',
    '--user-data-dir=' + dir,
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-background-networking',
    '--disable-component-update',
    '--disable-default-apps',
    '--disable-sync',
    '--disable-extensions',
    '--disable-features=Translate,MediaRouter',
    '--metrics-recording-only',
    '--mute-audio',
    '--window-size=1000,720',
    'about:blank',
  ];
  if (headless) args.unshift('--headless=new');
  const proc = spawn(exe, args, { stdio: 'ignore' });

  let exited = false;
  proc.on('exit', () => { exited = true; });

  const portFile = path.join(dir, 'DevToolsActivePort');
  try {
    await waitForFile(portFile, 20000);
  } catch (err) {
    proc.kill('SIGKILL');
    if (exited) throw new Error('Chrome 启动后立即退出（headless 模式不可用？）');
    throw err;
  }
  const [devPort] = fs.readFileSync(portFile, 'utf8').split('\n');

  const version = await (await fetch(`http://127.0.0.1:${devPort}/json/version`)).json();
  const browser = await Connection.open(version.webSocketDebuggerUrl);

  const { targetId } = await browser.send('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await browser.send('Target.attachToTarget', { targetId, flatten: true });
  await browser.send('Page.enable', {}, sessionId);
  await browser.send('Runtime.enable', {}, sessionId);
  // 视口做实尺寸，指针坐标可预期。
  await browser.send('Emulation.setDeviceMetricsOverride', {
    width: 1000, height: 720, deviceScaleFactor: 1, mobile: false,
  }, sessionId);

  const page = new Page(browser, sessionId, targetId);

  async function close() {
    // Browser.close 可能不让 Promise 落地（连接被浏览器关掉），所以只发不等。
    try { browser.send('Browser.close').catch(() => {}); } catch (e) { /* 忽略 */ }
    browser.close();
    if (!exited) {
      try { proc.kill('SIGKILL'); } catch (e) { /* 忽略 */ }
    }
    // 缩短清理失败对测试退出的影响。
    const deadline = Date.now() + 3000;
    while (!exited && Date.now() < deadline) await sleep(25);
    try { fs.rmSync(dir, { recursive: true, force: true }); } catch (e) { /* 忽略 */ }
  }

  return { page, browser, proc, dir, close, port: Number(devPort) };
}

module.exports = { launchChrome, chromePath };
