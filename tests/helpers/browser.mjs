/**
 * 真实浏览器测试助手：通过 Chrome DevTools Protocol 驱动本机 headless Chrome。
 *
 * 只连接 127.0.0.1 上由测试自己启动的 Chrome；不访问任何外网。
 */
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { once } from 'node:events';

const CHROME_CANDIDATES = [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
];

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

function removeDir(dir) {
  for (let attempt = 0; attempt < 5; attempt += 1) {
    try {
      fs.rmSync(dir, { recursive: true, force: true, maxRetries: 3, retryDelay: 50 });
      return;
    } catch {
      // Chrome 退出时可能仍在写 profile，短暂重试
    }
  }
}

export async function launchChrome() {
  const chrome = findChrome();
  if (!chrome) throw new Error('未找到本机 Chrome/Chromium，无法执行真实浏览器测试');

  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'press-chrome-'));
  const proc = spawn(
    chrome,
    [
      '--headless=new',
      '--remote-debugging-port=0',
      `--user-data-dir=${userDataDir}`,
      '--no-first-run',
      '--no-default-browser-check',
      '--no-default-browser-check',
      '--disable-background-networking',
      '--disable-component-update',
      '--disable-default-apps',
      '--disable-sync',
      '--disable-extensions',
      '--disable-features=Translate,OptimizationHints',
      '--metrics-recording-only',
      '--mute-audio',
      '--hide-scrollbars',
      '--window-size=1000,900',
      'about:blank',
    ],
    { stdio: ['ignore', 'ignore', 'pipe'] },
  );

  let stderr = '';
  const wsUrl = await new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      reject(new Error(`Chrome 启动超时：\n${stderr}`));
    }, 20000);
    proc.stderr.on('data', (chunk) => {
      stderr += chunk.toString();
      const match = stderr.match(/DevTools listening on (ws:\/\/\S+)/);
      if (match) {
        clearTimeout(timer);
        resolve(match[1]);
      }
    });
    proc.once('exit', (code) => {
      clearTimeout(timer);
      reject(new Error(`Chrome 提前退出（code=${code}）：\n${stderr}`));
    });
  });

  proc.stderr.on('data', () => {});
  proc.stderr.resume();

  return {
    wsUrl,
    async close() {
      if (proc.exitCode === null) {
        proc.kill('SIGTERM');
        const done = once(proc, 'exit');
        const force = setTimeout(() => proc.kill('SIGKILL'), 5000);
        await done.catch(() => {});
        clearTimeout(force);
      }
      removeDir(userDataDir);
    },
  };
}

export function connect(wsUrl) {
  const ws = new WebSocket(wsUrl);
  let nextId = 1;
  const pending = new Map();
  const listeners = new Map();

  ws.addEventListener('message', (event) => {
    const message = JSON.parse(event.data);
    if (message.id !== undefined) {
      const entry = pending.get(message.id);
      if (!entry) return;
      pending.delete(message.id);
      if (message.error) entry.reject(new Error(JSON.stringify(message.error)));
      else entry.resolve(message.result);
      return;
    }
    for (const fn of listeners.get(message.method) ?? []) {
      fn(message.params ?? {}, message.sessionId ?? null);
    }
  });

  const ready = new Promise((resolve, reject) => {
    ws.addEventListener('open', resolve, { once: true });
    ws.addEventListener('error', () => reject(new Error('CDP 连接失败')), { once: true });
  });

  return {
    ready,
    send(method, params = {}, sessionId) {
      const id = nextId++;
      const payload = { id, method, params };
      if (sessionId) payload.sessionId = sessionId;
      ws.send(JSON.stringify(payload));
      return new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
    },
    on(method, fn) {
      if (!listeners.has(method)) listeners.set(method, []);
      listeners.get(method).push(fn);
    },
    off(method, fn) {
      const list = listeners.get(method);
      if (!list) return;
      const index = list.indexOf(fn);
      if (index >= 0) list.splice(index, 1);
    },
    waitFor(method, sessionId, timeoutMs = 15000) {
      return new Promise((resolve, reject) => {
        let timer;
        const handler = (params, sid) => {
          if (sid !== sessionId) return;
          cleanup();
          resolve(params);
        };
        const cleanup = () => {
          clearTimeout(timer);
          this.off(method, handler);
        };
        timer = setTimeout(() => {
          cleanup();
          reject(new Error(`等待 ${method} 超时`));
        }, timeoutMs);
        this.on(method, handler);
      });
    },
    close() {
      try {
        ws.close();
      } catch {
        // 已关闭
      }
    },
  };
}

/**
 * 一个页面页签。记录该页签自身的网络请求与响应字节数。
 */
export async function openPage(cdp, url = 'about:blank') {
  const { targetId } = await cdp.send('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true });

  const requests = [];
  const responses = new Map();

  const onRequest = (params, sid) => {
    if (sid !== sessionId) return;
    requests.push({
      requestId: params.requestId,
      url: params.request.url,
      method: params.request.method,
      type: params.type,
      at: Date.now(),
    });
  };
  const onFinished = (params, sid) => {
    if (sid !== sessionId) return;
    responses.set(params.requestId, params.encodedDataLength);
  };
  const onFailed = (params, sid) => {
    if (sid !== sessionId) return;
    responses.set(params.requestId, 0);
  };

  cdp.on('Network.requestWillBeSent', onRequest);
  cdp.on('Network.loadingFinished', onFinished);
  cdp.on('Network.loadingFailed', onFailed);

  await cdp.send('Page.enable', {}, sessionId);
  await cdp.send('Runtime.enable', {}, sessionId);
  await cdp.send('Network.enable', {}, sessionId);
  await cdp.send('Emulation.setDeviceMetricsOverride', {
    width: 1000,
    height: 900,
    deviceScaleFactor: 1,
    mobile: false,
  }, sessionId);

  const page = {
    targetId,
    sessionId,
    async goto(targetUrl, { waitFor = 'load' } = {}) {
      const loaded = cdp.waitFor('Page.loadEventFired', sessionId);
      const result = await cdp.send('Page.navigate', { url: targetUrl }, sessionId);
      if (result.errorText) throw new Error(`导航失败：${result.errorText}`);
      if (waitFor === 'load') await loaded;
      return result;
    },
    async evaluate(expression) {
      const result = await cdp.send(
        'Runtime.evaluate',
        { expression, awaitPromise: true, returnByValue: true, userGesture: true },
        sessionId,
      );
      if (result.exceptionDetails) {
        const details = result.exceptionDetails;
        throw new Error(
          details.exception?.description ?? details.text ?? '页面内求值异常',
        );
      }
      return result.result.value;
    },
    async click(selector) {
      return page.evaluate(`(() => {
        const el = document.querySelector(${JSON.stringify(selector)});
        if (!el) throw new Error('找不到元素: ' + ${JSON.stringify(selector)});
        el.click();
        return true;
      })()`);
    },
    async waitUntil(predicateSource, { timeoutMs = 8000, label = '条件' } = {}) {
      const started = Date.now();
      while (Date.now() - started < timeoutMs) {
        const value = await page.evaluate(predicateSource);
        if (value) return value;
        await new Promise((resolve) => setTimeout(resolve, 25));
      }
      throw new Error(`等待${label}超时`);
    },
    /** 记录到的块请求（/releases/*.bin）。 */
    blockRequests() {
      return requests.filter((entry) => /\/releases\/[^/]+\.bin$/.test(entry.url));
    },
    /** 逐块读取响应体真实长度（字节），比 encodedDataLength 更准确。 */
    async blockResponseSizes() {
      const out = [];
      for (const entry of page.blockRequests()) {
        const { body, base64Encoded } = await cdp.send(
          'Network.getResponseBody',
          { requestId: entry.requestId },
          sessionId,
        );
        const bytes = base64Encoded
          ? Buffer.from(body, 'base64').length
          : Buffer.byteLength(body, 'utf8');
        out.push({ url: entry.url, bytes });
      }
      return out;
    },
    /** 逐块读取响应体原文（用于内容断言）。 */
    async blockResponseText(name) {
      const entry = page.blockRequests().find((item) => item.url.endsWith(`/${name}`));
      if (!entry) throw new Error(`未记录到 ${name} 的请求`);
      const { body, base64Encoded } = await cdp.send(
        'Network.getResponseBody',
        { requestId: entry.requestId },
        sessionId,
      );
      return base64Encoded ? Buffer.from(body, 'base64').toString('utf8') : body;
    },
    allRequests() {
      return requests.slice();
    },
    clearRequests() {
      requests.length = 0;
      responses.clear();
    },
    async close() {
      cdp.off('Network.requestWillBeSent', onRequest);
      cdp.off('Network.loadingFinished', onFinished);
      cdp.off('Network.loadingFailed', onFailed);
      await cdp.send('Target.closeTarget', { targetId }).catch(() => {});
    },
  };

  if (url !== 'about:blank') await page.goto(url);
  return page;
}
