// 极简 CDP 驱动：仅使用 Node 内置模块（child_process/fs/net 风格 + 全局 fetch/WebSocket），
// 不依赖 Playwright/Puppeteer，也不联网安装任何包。
// 用于真实启动本机 Google Chrome（无头），驱动真实鼠标输入、收集真实网络请求与页面计时。
import { spawn } from 'node:child_process';
import { mkdtempSync, readFileSync, existsSync, rmSync, mkdirSync } from 'node:fs';
import { writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';

const DEFAULT_CHROME_PATHS = [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
];

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function waitForDevToolsPort(portFile, timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs;
  let lastError;
  while (Date.now() < deadline) {
    try {
      if (existsSync(portFile)) {
        const raw = readFileSync(portFile, 'utf8').trim();
        const port = Number(raw.split('\n')[0]);
        if (Number.isInteger(port) && port > 0) return port;
      }
    } catch (error) {
      lastError = error;
    }
    await sleep(60);
  }
  throw new Error(`等待 Chrome DevTools 端口文件超时: ${portFile} ${lastError?.message || ''}`);
}

async function fetchJson(url, timeoutMs = 5000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(url, { signal: controller.signal });
    if (!response.ok) throw new Error(`HTTP ${response.status} for ${url}`);
    return await response.json();
  } finally {
    clearTimeout(timer);
  }
}

/** 启动无头 Chrome 并连接浏览器级 CDP 端点。 */
export async function launchChrome(options = {}) {
  const chromePath = options.chromePath
    || process.env.CHROME_BIN
    || DEFAULT_CHROME_PATHS.find((p) => existsSync(p))
    || 'google-chrome';

  const userDataDir = mkdtempSync(join(tmpdir(), 'feedback-studio-cdp-'));
  const args = [
    '--headless=new',
    '--disable-gpu',
    '--no-sandbox',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-background-timer-throttling',
    '--disable-sync',
    '--disable-component-update',
    '--disable-default-apps',
    '--disable-popup-blocking',
    '--mute-audio',
    '--window-size=1280,900',
    '--remote-debugging-port=0',
    `--user-data-dir=${userDataDir}`,
    ...(options.extraArgs || []),
  ];

  const proc = spawn(chromePath, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  let stderrBuffer = '';
  proc.stderr.on('data', (chunk) => { stderrBuffer += chunk.toString(); });
  proc.stdout.on('data', () => {});
  let exitCode = null;
  proc.on('exit', (code) => { exitCode = code; });

  const portFile = join(userDataDir, 'DevToolsActivePort');
  let port;
  try {
    port = await waitForDevToolsPort(portFile, options.launchTimeoutMs || 20000);
  } catch (error) {
    proc.kill('SIGKILL');
    throw new Error(`无法启动 Chrome（${chromePath}）：${error.message}\n${stderrBuffer.slice(-800)}`);
  }

  let versionInfo;
  try {
    versionInfo = await fetchJson(`http://127.0.0.1:${port}/json/version`);
  } catch (error) {
    proc.kill('SIGKILL');
    throw new Error(`无法连接 Chrome DevTools 端点 127.0.0.1:${port}：${error.message}\n${stderrBuffer.slice(-800)}`);
  }

  const ws = new WebSocket(versionInfo.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener('open', resolve, { once: true });
    ws.addEventListener('error', () => reject(new Error('CDP WebSocket 连接失败')), { once: true });
  });

  let nextId = 1;
  const pending = new Map();
  const eventHandlers = new Set();

  ws.addEventListener('message', (event) => {
    let message;
    try {
      message = JSON.parse(event.data);
    } catch {
      return;
    }
    if (message.id && pending.has(message.id)) {
      const waiter = pending.get(message.id);
      pending.delete(message.id);
      if (message.error) {
        waiter.reject(new Error(`CDP 命令失败 ${message.method || ''}: ${message.error.message} (${message.error.code})`));
      } else {
        waiter.resolve(message.result);
      }
      return;
    }
    for (const handler of eventHandlers) {
      try {
        handler(message);
      } catch {
        // 事件处理器异常不应中断 CDP 消息循环。
      }
    }
  });

  function send(method, params = {}, sessionId) {
    const id = nextId += 1;
    const payload = { id, method, params };
    if (sessionId) payload.sessionId = sessionId;
    return new Promise((resolve, reject) => {
      pending.set(id, { resolve, reject });
      ws.send(JSON.stringify(payload));
    });
  }

  function onAnyEvent(handler) {
    eventHandlers.add(handler);
    return () => eventHandlers.delete(handler);
  }

  async function newPage(url = 'about:blank') {
    const { targetId } = await send('Target.createTarget', { url });
    const attachResult = await send('Target.attachToTarget', { targetId, flatten: true });
    const sessionId = attachResult.sessionId;
    return createPageSession({
      targetId,
      sessionId,
      sendSession: (method, params) => send(method, params, sessionId),
      onAnyEvent,
      closeTarget: () => send('Target.closeTarget', { targetId }).catch(() => {}),
    });
  }

  return {
    chromePath,
    browserVersion: versionInfo.Browser || 'unknown',
    port,
    userDataDir,
    exitCode: () => exitCode,
    stderr: () => stderrBuffer,
    newPage,
    async close() {
      try {
        ws.close();
      } catch {
        // ignore
      }
      proc.kill('SIGTERM');
      await sleep(150);
      if (!proc.killed) proc.kill('SIGKILL');
      try {
        rmSync(userDataDir, { recursive: true, force: true });
      } catch {
        // 临时目录清理失败不影响测试结论。
      }
    },
  };
}

function createPageSession({ targetId, sessionId, sendSession, onAnyEvent, closeTarget }) {
  /** @type {Array<{requestId:string,url:string,method:string,type:string}>} */
  const requests = [];
  /** @type {Array<{requestId:string,url:string,status:number}>} */
  const responses = [];
  const domainListeners = new Map();

  const unsubscribe = onAnyEvent((message) => {
    if (message.sessionId !== sessionId) return;
    if (message.method === 'Network.requestWillBeSent') {
      const params = message.params;
      requests.push({
        requestId: params.requestId,
        url: params.request.url,
        method: params.request.method,
        type: params.type,
      });
    } else if (message.method === 'Network.responseReceived') {
      const params = message.params;
      responses.push({
        requestId: params.requestId,
        url: params.response.url,
        status: params.response.status,
      });
    }
    const handlers = domainListeners.get(message.method);
    if (handlers) {
      for (const handler of handlers) {
        try {
          handler(message.params);
        } catch {
          // 单个监听器异常不影响其它监听器。
        }
      }
    }
  });

  const page = {
    targetId,
    sessionId,
    requests,
    responses,

    async enable() {
      await sendSession('Page.enable');
      await sendSession('Runtime.enable');
      await sendSession('Network.enable');
    },

    on(method, handler) {
      if (!domainListeners.has(method)) domainListeners.set(method, new Set());
      domainListeners.get(method).add(handler);
      return () => domainListeners.get(method)?.delete(handler);
    },

    async navigate(url, { loadTimeoutMs = 15000 } = {}) {
      let loadFired = false;
      const offLoad = page.on('Page.loadEventFired', () => { loadFired = true; });
      try {
        await sendSession('Page.navigate', { url });
        const deadline = Date.now() + loadTimeoutMs;
        while (!loadFired && Date.now() < deadline) await sleep(25);
      } finally {
        offLoad();
      }
      await sleep(60);
    },

    async eval(expression) {
      const result = await sendSession('Runtime.evaluate', {
        expression,
        returnByValue: true,
        awaitPromise: true,
      });
      if (result.exceptionDetails) {
        const details = result.exceptionDetails;
        const error = new Error(details.exception?.description || details.text || '页面脚本异常');
        error.exceptionDetails = details;
        throw error;
      }
      return result.result.value;
    },

    async waitFor(expression, { timeoutMs = 12000, intervalMs = 40, label } = {}) {
      const deadline = Date.now() + timeoutMs;
      let lastValue;
      let lastError;
      while (Date.now() < deadline) {
        try {
          lastValue = await page.eval(expression);
          if (lastValue) return lastValue;
        } catch (error) {
          lastError = error;
        }
        await sleep(intervalMs);
      }
      throw new Error(`等待条件超时（${label || expression}）。last=${JSON.stringify(lastValue)} ${lastError?.message || ''}`);
    },

    /** 返回选择器中心坐标（并滚动到可见），供真实 CDP 鼠标事件点击。 */
    async rect(selector) {
      return page.eval(`(() => {
        const el = document.querySelector(${JSON.stringify(selector)});
        if (!el) return null;
        el.scrollIntoView({ block: 'center', inline: 'center' });
        const r = el.getBoundingClientRect();
        return { x: r.x, y: r.y, width: r.width, height: r.height, visible: r.width > 0 && r.height > 0 };
      })()`);
    },

    async click(selector) {
      const rect = await page.rect(selector);
      if (!rect) throw new Error(`点击失败：页面中找不到选择器 ${selector}`);
      if (!rect.visible) throw new Error(`点击失败：${selector} 不可见（零尺寸或隐藏）`);
      const x = rect.x + rect.width / 2;
      const y = rect.y + rect.height / 2;
      await sendSession('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y });
      await sendSession('Input.dispatchMouseEvent', {
        type: 'mousePressed', x, y, button: 'left', buttons: 1, clickCount: 1,
      });
      await sendSession('Input.dispatchMouseEvent', {
        type: 'mouseReleased', x, y, button: 'left', buttons: 0, clickCount: 1,
      });
      await sleep(30);
    },

    async selectValue(selector, value) {
      return page.eval(`(() => {
        const el = document.querySelector(${JSON.stringify(selector)});
        if (!el) throw new Error('select 不存在: ${selector}');
        const setter = Object.getOwnPropertyDescriptor(window.HTMLSelectElement.prototype, 'value').set;
        setter.call(el, ${JSON.stringify(value)});
        el.dispatchEvent(new Event('change', { bubbles: true }));
        return el.value;
      })()`);
    },

    scaleScriptRequests() {
      return requests.filter((r) => /\/src\/scale-panel\.js(?:\?|$)/.test(r.url));
    },

    /** 截取当前页面 PNG（默认整页），用于人工/视觉核验。 */
    async screenshot(filePath, { fullPage = true } = {}) {
      mkdirSync(dirname(filePath), { recursive: true });
      const params = { format: 'png' };
      if (fullPage) params.captureBeyondViewport = true;
      const { data } = await sendSession('Page.captureScreenshot', params);
      await writeFile(filePath, Buffer.from(data, 'base64'));
      return filePath;
    },

    legacyScriptRequests() {
      return requests.filter((r) => /\/tests\/fixtures\/legacy-scale\.js(?:\?|$)/.test(r.url));
    },

    async destroy() {
      unsubscribe();
      await closeTarget();
    },
  };

  return page;
}
