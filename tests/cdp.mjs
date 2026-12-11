// 极简 Chrome DevTools Protocol 客户端：只用 Node 内置 WebSocket，不引入依赖。
import { spawn } from 'node:child_process';
import { setTimeout as delay } from 'node:timers/promises';

export async function waitFor(fn, { timeout = 15000, interval = 100, label = 'condition' } = {}) {
  const started = Date.now();
  let lastErr;
  while (Date.now() - started < timeout) {
    try {
      const value = await fn();
      if (value) return value;
    } catch (err) {
      lastErr = err;
    }
    await delay(interval);
  }
  throw new Error(`timeout waiting for ${label}${lastErr ? `: ${lastErr.message}` : ''}`);
}

export class CDPSession {
  constructor(wsUrl) {
    this.wsUrl = wsUrl;
    this.id = 0;
    this.pending = new Map();
    this.listeners = new Map();
  }

  async connect() {
    this.ws = new WebSocket(this.wsUrl);
    await new Promise((resolve, reject) => {
      this.ws.addEventListener('open', resolve, { once: true });
      this.ws.addEventListener('error', () => reject(new Error('websocket error')), { once: true });
    });
    this.ws.addEventListener('message', (event) => {
      const msg = JSON.parse(event.data);
      if (msg.id !== undefined) {
        const pending = this.pending.get(msg.id);
        if (!pending) return;
        this.pending.delete(msg.id);
        if (msg.error) pending.reject(new Error(`${msg.error.message} (${msg.error.code})`));
        else pending.resolve(msg.result);
        return;
      }
      const key = `${msg.sessionId || ''}:${msg.method}`;
      for (const cb of this.listeners.get(key) || []) cb(msg.params);
      for (const cb of this.listeners.get(`*:${msg.method}`) || []) cb(msg.params, msg.sessionId);
    });
    return this;
  }

  send(method, params = {}, sessionId) {
    const id = ++this.id;
    const payload = { id, method, params };
    if (sessionId) payload.sessionId = sessionId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify(payload));
    });
  }

  on(method, cb, sessionId) {
    const key = `${sessionId || ''}:${method}`;
    if (!this.listeners.has(key)) this.listeners.set(key, new Set());
    this.listeners.get(key).add(cb);
    return () => this.listeners.get(key)?.delete(cb);
  }

  close() {
    try { this.ws.close(); } catch { /* ignore */ }
  }
}

export async function fetchJson(url, { method = 'GET' } = {}) {
  const res = await fetch(url, { method });
  if (!res.ok) throw new Error(`${method} ${url} -> ${res.status}`);
  const text = await res.text();
  return text ? JSON.parse(text) : null;
}

// 连接到 Chrome 浏览器级端点，并返回可打开页面的会话句柄。
export async function connectBrowser(port) {
  const version = await waitFor(
    async () => {
      try { return await fetchJson(`http://127.0.0.1:${port}/json/version`); } catch { return null; }
    },
    { label: 'chrome devtools endpoint' },
  );
  const session = await new CDPSession(version.webSocketDebuggerUrl).connect();
  return { session, version };
}

export async function newPage(browserSession) {
  const { targetId } = await browserSession.send('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await browserSession.send('Target.attachToTarget', { targetId, flatten: true });
  return { targetId, sessionId };
}

export async function closePage(browserSession, targetId) {
  await browserSession.send('Target.closeTarget', { targetId });
}

export function appUrl(base, path = '/') {
  return new URL(path, base).toString();
}
