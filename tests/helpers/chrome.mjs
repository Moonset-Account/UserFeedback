// Minimal, dependency-free Chrome DevTools Protocol client used by the
// real-browser tests. It only ever talks to a locally spawned Chrome process
// and a loopback HTTP server.
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const CHROME_CANDIDATES = [
  process.env.CHROME_PATH,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
];

export function findChrome() {
  for (const candidate of CHROME_CANDIDATES) {
    if (!candidate) continue;
    try {
      if (fs.statSync(candidate).isFile()) return candidate;
    } catch {
      /* keep looking */
    }
  }
  return null;
}

export function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function withTimeout(promise, ms, label) {
  let timer;
  const timeout = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error(`Timed out after ${ms}ms: ${label}`)), ms);
  });
  try {
    return await Promise.race([promise, timeout]);
  } finally {
    clearTimeout(timer);
  }
}

class CdpConnection {
  constructor(ws, log = () => {}) {
    this.ws = ws;
    this.log = log;
    this.nextId = 1;
    this.pending = new Map();
    this.listeners = new Set();
    ws.addEventListener('message', (event) => this.#onMessage(event.data));
    ws.addEventListener('close', () => {
      for (const { reject, method } of this.pending.values()) {
        reject(new Error(`CDP connection closed while waiting for ${method}`));
      }
      this.pending.clear();
    });
  }

  #onMessage(raw) {
    let message;
    try {
      message = JSON.parse(raw);
    } catch {
      this.log('cdp: unparseable message');
      return;
    }
    if (message.id !== undefined) {
      const pending = this.pending.get(message.id);
      if (!pending) return;
      this.pending.delete(message.id);
      if (message.error) {
        pending.reject(
          new Error(`CDP ${pending.method} failed: ${message.error.message} (${message.error.code})`),
        );
      } else {
        pending.resolve(message.result ?? {});
      }
      return;
    }
    for (const listener of this.listeners) listener(message);
  }

  send(method, params = {}, sessionId) {
    const id = this.nextId++;
    const payload = { id, method, params };
    if (sessionId) payload.sessionId = sessionId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject, method });
      try {
        this.ws.send(JSON.stringify(payload));
      } catch (error) {
        this.pending.delete(id);
        reject(error);
      }
    });
  }

  onMessage(listener) {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  close() {
    try {
      this.ws.close();
    } catch {
      /* ignore */
    }
  }
}

function flattenFrameTree(node, out = []) {
  out.push(node.frame);
  for (const child of node.childFrames ?? []) flattenFrameTree(child, out);
  return out;
}

export class Page {
  constructor(connection, sessionId, targetId, log) {
    this.connection = connection;
    this.sessionId = sessionId;
    this.targetId = targetId;
    this.log = log;
    this.contexts = new Map(); // frameId -> contextId
    this.frameUrls = new Map(); // frameId -> last committed url
    this.requests = [];
    this.requestFailures = [];
    this.exceptions = [];
    this.consoleMessages = [];
    this.loadCount = 0;
    this.lastLoadAt = 0;
    this.loadWaiters = new Set();
    this.readyState = 'loading';
    this._unsubscribe = null;
  }

  async init() {
    this._unsubscribe = this.connection.onMessage((message) => {
      if (message.sessionId && message.sessionId !== this.sessionId) return;
      this.#onEvent(message);
    });
    await this.send('Page.enable');
    await this.send('Runtime.enable');
    await this.send('Network.enable');
    await this.send('Log.enable');
  }

  #onEvent(message) {
    const { method, params } = message;
    if (method === 'Runtime.executionContextCreated') {
      const context = params.context;
      const aux = context.auxData ?? {};
      if (aux.isDefault && aux.frameId) {
        this.contexts.set(aux.frameId, context.id);
      }
      return;
    }
    if (method === 'Runtime.executionContextDestroyed') {
      for (const [frameId, contextId] of this.contexts) {
        if (contextId === params.executionContextId) this.contexts.delete(frameId);
      }
      return;
    }
    if (method === 'Runtime.executionContextsCleared') {
      this.contexts.clear();
      return;
    }
    if (method === 'Page.frameNavigated') {
      if (params.frame) this.frameUrls.set(params.frame.id, params.frame.url);
      return;
    }
    if (method === 'Page.frameDetached') {
      this.frameUrls.delete(params.frameId);
      return;
    }
    if (method === 'Page.loadEventFired') {
      this.loadCount += 1;
      this.lastLoadAt = Date.now();
      for (const resolve of this.loadWaiters) resolve();
      this.loadWaiters.clear();
      return;
    }
    if (method === 'Network.requestWillBeSent') {
      this.requests.push({
        url: params.request.url,
        method: params.request.method,
        type: params.type,
      });
      return;
    }
    if (method === 'Network.loadingFailed') {
      this.requestFailures.push({
        errorText: params.errorText,
        blockedReason: params.blockedReason,
        type: params.type,
      });
      return;
    }
    if (method === 'Runtime.exceptionThrown') {
      const details = params.exceptionDetails;
      this.exceptions.push(details?.exception?.description ?? details?.text ?? 'unknown exception');
      return;
    }
    if (method === 'Log.entryAdded') {
      const entry = params.entry;
      if (entry.level === 'error') {
        this.consoleMessages.push({ level: entry.level, text: entry.text });
      }
    }
  }

  send(method, params = {}) {
    return this.connection.send(method, params, this.sessionId);
  }

  async goto(url, { timeout = 15000 } = {}) {
    const startLoad = this.loadCount;
    await this.send('Page.navigate', { url });
    await withTimeout(
      new Promise((resolve) => {
        if (this.loadCount > startLoad) return resolve();
        this.loadWaiters.add(resolve);
      }),
      timeout,
      `load of ${url}`,
    );
    await this.waitForTopLevelReady(timeout);
  }

  async waitForTopLevelReady(timeout = 15000) {
    const deadline = Date.now() + timeout;
    for (;;) {
      try {
        const frames = await this.frames();
        const main = frames.find((frame) => !frame.parentId);
        if (main) {
          const state = await this.evaluate(main.id, 'document.readyState');
          if (state === 'complete') return;
        }
      } catch (error) {
        this.log(`waitForTopLevelReady retry: ${error.message}`);
      }
      if (Date.now() > deadline) throw new Error('Timed out waiting for document to be ready');
      await delay(50);
    }
  }

  async frames() {
    const { frameTree } = await this.send('Page.getFrameTree');
    return flattenFrameTree(frameTree);
  }

  async waitForContext(frameId, timeout = 10000) {
    const deadline = Date.now() + timeout;
    while (Date.now() < deadline) {
      const contextId = this.contexts.get(frameId);
      if (contextId !== undefined) return contextId;
      await delay(30);
    }
    throw new Error(`No default execution context for frame ${frameId}`);
  }

  async evaluate(frameId, expression, options = {}) {
    const { userGesture = false, awaitPromise = false, timeout = 10000 } = options;
    const deadline = Date.now() + timeout;
    for (;;) {
      const contextId = await this.waitForContext(frameId, timeout);
      try {
        const result = await this.send('Runtime.evaluate', {
          expression,
          contextId,
          userGesture,
          awaitPromise,
          returnByValue: true,
          timeout,
        });
        if (result.exceptionDetails) {
          const description =
            result.exceptionDetails.exception?.description ??
            result.exceptionDetails.text ??
            'evaluation failed';
          throw new Error(description);
        }
        return result.result?.value;
      } catch (error) {
        const message = String(error.message);
        if (
          Date.now() < deadline &&
          (message.includes('Cannot find context') ||
            message.includes('Execution context was destroyed') ||
            message.includes('context with specified id') ||
            message.includes('Inspected target navigated'))
        ) {
          await delay(50);
          continue;
        }
        throw error;
      }
    }
  }

  async waitForExpression(frameId, expression, { timeout = 10000, interval = 50 } = {}) {
    const deadline = Date.now() + timeout;
    let lastError;
    while (Date.now() < deadline) {
      try {
        if (await this.evaluate(frameId, expression, { timeout: 2000 })) return true;
      } catch (error) {
        lastError = error;
      }
      await delay(interval);
    }
    throw new Error(
      `Timed out waiting for expression in frame ${frameId}: ${expression}${
        lastError ? ` (last error: ${lastError.message})` : ''
      }`,
    );
  }

  async findFrame(predicate, { timeout = 15000 } = {}) {
    const deadline = Date.now() + timeout;
    while (Date.now() < deadline) {
      const frames = await this.frames();
      const match = frames.find(predicate);
      if (match) {
        await this.waitForContext(match.id);
        return match;
      }
      await delay(50);
    }
    const urls = (await this.frames()).map((frame) => frame.url);
    throw new Error(`Frame not found. Known frames: ${JSON.stringify(urls)}`);
  }

  async close() {
    this._unsubscribe?.();
    try {
      await this.connection.send('Target.closeTarget', { targetId: this.targetId });
    } catch {
      /* ignore */
    }
  }
}

export class Browser {
  constructor(connection, child, userDataDir, log) {
    this.connection = connection;
    this.child = child;
    this.userDataDir = userDataDir;
    this.log = log;
    this.closed = false;
  }

  static async launch({ log = () => {}, timeout = 20000 } = {}) {
    const binary = findChrome();
    if (!binary) {
      throw new Error(
        'No Chrome/Chromium binary found. Set CHROME_PATH to a local Chrome executable to run the browser tests.',
      );
    }
    const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'exhibition-chrome-'));
    const args = [
      '--headless=new',
      '--remote-debugging-port=0',
      `--user-data-dir=${userDataDir}`,
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-background-networking',
      '--disable-component-update',
      '--disable-sync',
      '--disable-default-apps',
      '--disable-extensions',
      '--disable-breakpad',
      '--disable-features=Translate,MediaRouter,OptimizationHints,AutofillServerCommunication,CertificateTransparencyComponentUpdater',
      '--metrics-recording-only',
      '--mute-audio',
      '--hide-scrollbars',
      '--window-size=1280,900',
      // Deny every host except the loopback address the test server binds to.
      '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
      'about:blank',
    ];
    const child = spawn(binary, args, { stdio: ['ignore', 'ignore', 'pipe'] });
    let stderr = '';
    const url = await withTimeout(
      new Promise((resolve, reject) => {
        child.stderr.setEncoding('utf8');
        child.stderr.on('data', (chunk) => {
          stderr += chunk;
          const match = /DevTools listening on (ws:\/\/\S+)/.exec(stderr);
          if (match) resolve(match[1]);
        });
        child.once('error', reject);
        child.once('exit', (code, signal) => {
          reject(new Error(`Chrome exited before DevTools started (code=${code}, signal=${signal})`));
        });
      }),
      timeout,
      'Chrome DevTools startup',
    );
    const ws = new WebSocket(url);
    await withTimeout(
      new Promise((resolve, reject) => {
        ws.addEventListener('open', resolve, { once: true });
        ws.addEventListener('error', () => reject(new Error('Failed to open CDP WebSocket')), {
          once: true,
        });
      }),
      timeout,
      'CDP WebSocket open',
    );
    const connection = new CdpConnection(ws, log);
    return new Browser(connection, child, userDataDir, log);
  }

  async newPage() {
    const { targetId } = await this.connection.send('Target.createTarget', { url: 'about:blank' });
    const { sessionId } = await this.connection.send('Target.attachToTarget', {
      targetId,
      flatten: true,
    });
    const page = new Page(this.connection, sessionId, targetId, this.log);
    await page.init();
    return page;
  }

  async close() {
    if (this.closed) return;
    this.closed = true;
    try {
      await withTimeout(this.connection.send('Browser.close'), 5000, 'Browser.close');
    } catch (error) {
      this.log(`Browser.close failed: ${error.message}`);
      try {
        this.child.kill('SIGKILL');
      } catch {
        /* ignore */
      }
    }
    this.connection.close();
    await withTimeout(
      new Promise((resolve) => {
        if (this.child.exitCode !== null) return resolve();
        this.child.once('exit', resolve);
      }),
      5000,
      'Chrome exit',
    ).catch(() => {});
    try {
      fs.rmSync(this.userDataDir, { recursive: true, force: true });
    } catch {
      /* ignore */
    }
  }
}
