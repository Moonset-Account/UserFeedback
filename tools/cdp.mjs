/**
 * 极简 Chrome DevTools Protocol 驱动：无第三方依赖。
 * 启动无头 Chrome，打开页面，等待脚本就绪后读取 DOM / 执行 JS。
 */
import { spawn } from 'node:child_process';

const DEFAULT_PORT_ARGS = ['--remote-debugging-port=0'];

export function launchChrome(browserPath, { profileDir, extraArgs = [] } = {}) {
  const args = [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-sync',
    '--no-proxy-server',
    ...DEFAULT_PORT_ARGS,
    `--user-data-dir=${profileDir}`,
    ...extraArgs,
    'about:blank',
  ];
  const child = spawn(browserPath, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  let stderr = '';
  const wsEndpoint = new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`等待 DevTools 端口超时\n${stderr.slice(-1500)}`)), 30000);
    child.stderr.on('data', (chunk) => {
      stderr += chunk;
      const match = stderr.match(/DevTools listening on (ws:\/\/\S+)/);
      if (match) {
        clearTimeout(timer);
        resolve(match[1]);
      }
    });
    child.on('exit', (code) => {
      clearTimeout(timer);
      reject(new Error(`Chrome 提前退出，code=${code}\n${stderr.slice(-1500)}`));
    });
  });

  return {
    child,
    wsEndpoint,
    getStderr: () => stderr,
    async close() {
      if (child.exitCode === null) {
        child.kill('SIGKILL');
        await new Promise((resolve) => child.once('exit', resolve));
      }
    },
  };
}

/** 与浏览器级 WebSocket 建立连接（Node 22+ 自带 WebSocket）。 */
export async function connect(wsUrl) {
  const socket = new WebSocket(wsUrl);
  await new Promise((resolve, reject) => {
    socket.addEventListener('open', resolve, { once: true });
    socket.addEventListener('error', (event) => reject(new Error(`WebSocket 连接失败：${event.message || ''}`)), { once: true });
  });

  let nextId = 1;
  const pending = new Map();
  const listeners = new Set();

  socket.addEventListener('message', (event) => {
    const message = JSON.parse(event.data);
    if (message.id && pending.has(message.id)) {
      const { resolve, reject } = pending.get(message.id);
      pending.delete(message.id);
      if (message.error) reject(new Error(`${message.error.message} (${message.error.code})`));
      else resolve(message.result);
    } else if (message.method) {
      for (const listener of listeners) listener(message);
    }
  });

  return {
    send(method, params = {}, sessionId = undefined) {
      const id = nextId++;
      const payload = { id, method, params };
      if (sessionId) payload.sessionId = sessionId;
      socket.send(JSON.stringify(payload));
      return new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
    },
    on(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    close() {
      socket.close();
    },
  };
}

export async function openPage(client, url, { timeout = 30000 } = {}) {
  const { targetId } = await client.send('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await client.send('Target.attachToTarget', { targetId, flatten: true });

  const send = (method, params) => client.send(method, params, sessionId);
  await send('Page.enable');
  await send('Runtime.enable');
  await send('Log.enable');

  const consoleErrors = [];
  const exceptions = [];
  client.on((message) => {
    if (message.sessionId !== sessionId) return;
    if (message.method === 'Log.entryAdded' && message.params.entry.level === 'error') {
      consoleErrors.push(message.params.entry.text);
    }
    if (message.method === 'Runtime.exceptionThrown') {
      const d = message.params.exceptionDetails;
      exceptions.push(d.exception?.description || d.text);
    }
  });

  const loaded = new Promise((resolve) => {
    const off = client.on((message) => {
      if (message.sessionId === sessionId && message.method === 'Page.loadEventFired') {
        off();
        resolve();
      }
    });
  });

  await send('Page.navigate', { url });
  await Promise.race([loaded, new Promise((_, reject) => setTimeout(() => reject(new Error('页面 load 超时')), timeout))]);

  const evaluate = async (expression, { awaitPromise = true } = {}) => {
    const result = await send('Runtime.evaluate', {
      expression,
      awaitPromise,
      returnByValue: true,
      userGesture: true,
    });
    if (result.exceptionDetails) {
      throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
    }
    return result.result.value;
  };

  const waitFor = async (expression, { timeout: waitTimeout = 15000, interval = 50, label = expression } = {}) => {
    const started = Date.now();
    let last;
    while (Date.now() - started < waitTimeout) {
      last = await evaluate(expression);
      if (last) return last;
      await new Promise((resolve) => setTimeout(resolve, interval));
    }
    throw new Error(`等待超时：${label}（最后值 ${JSON.stringify(last)}）`);
  };

  return { targetId, sessionId, send, evaluate, waitFor, consoleErrors, exceptions };
}
