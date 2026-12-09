// Minimal Chrome DevTools Protocol driver using only Node built-ins
// (child_process + net + global fetch + global WebSocket). Used by the
// browser/perf tests to drive the installed Chrome headless over localhost.
// No npm dependencies, no network access beyond 127.0.0.1.
//
// Launch strategy (verified against the installed Chrome 158 under Rosetta):
// Node picks a free TCP port, Chrome is started with
// --remote-debugging-port=<port> and a workspace-local profile, and we poll
// http://127.0.0.1:<port>/json/version until the DevTools endpoint answers.
// Relying on the DevToolsActivePort file (port 0) is unreliable in some
// headless/Rosetta setups.

import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, rmSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import net from 'node:net';

const SLEEP_MS = 100;
const HERE = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = join(HERE, '..', '..');

export function defaultChromeBin() {
  if (process.env.CHROME_BIN && existsSync(process.env.CHROME_BIN)) {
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
  ];
  return candidates.find((p) => existsSync(p)) ?? null;
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** Ask the OS for a free loopback TCP port, then release it. */
export function pickFreePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
  });
}

async function waitForDevToolsHttp(port, child, timeoutMs = 45000) {
  const deadline = Date.now() + timeoutMs;
  let lastError = null;
  while (Date.now() < deadline) {
    if (child.exitCode !== null || child.signalCode !== null) {
      throw new Error(`Chrome exited early (code=${child.exitCode}, signal=${child.signalCode})`);
    }
    try {
      const response = await fetch(`http://127.0.0.1:${port}/json/version`);
      if (response.ok) return await response.json();
      lastError = new Error(`/json/version HTTP ${response.status}`);
    } catch (err) {
      lastError = err;
    }
    await sleep(SLEEP_MS);
  }
  throw new Error(
    `Timed out waiting for Chrome DevTools on port ${port}: ${lastError?.message ?? 'unknown error'}`,
  );
}

export async function launchChrome(options = {}) {
  const chromeBin = options.chromeBin ?? defaultChromeBin();
  if (!chromeBin) {
    throw new Error(
      'No Chrome/Chromium binary found. Set CHROME_BIN to a Chrome executable to run the browser tests.',
    );
  }

  const port = options.port ?? (await pickFreePort());
  const userDataDir =
    options.userDataDir ??
    join(REPO_ROOT, '.test-tmp', `chrome-${process.pid}-${Date.now()}`);
  mkdirSync(userDataDir, { recursive: true });

  const args = [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-dev-shm-usage',
    '--no-sandbox',
    `--remote-debugging-port=${port}`,
    '--remote-allow-origins=*',
    `--user-data-dir=${userDataDir}`,
    ...(options.extraArgs ?? []),
    'about:blank',
  ];

  const child = spawn(chromeBin, args, {
    stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env },
    // Own process group so close() can signal the browser AND its helpers.
    detached: true,
  });

  let stderr = '';
  child.stderr.on('data', (chunk) => {
    stderr += chunk.toString();
    if (stderr.length > 8000) stderr = stderr.slice(-8000);
  });
  child.stdout?.on('data', () => {
    /* Chrome is quiet on stdout in headless mode */
  });
  child.on('error', (err) => {
    chromeHandle.spawnError = err;
  });

  const chromeHandle = {
    child,
    userDataDir,
    chromeBin,
    port,
    spawnError: null,
    exitInfo: null,
    async close() {
      const signalGroup = (signal) => {
        try {
          process.kill(-child.pid, signal);
        } catch {
          try {
            child.kill(signal);
          } catch {
            /* already gone */
          }
        }
      };
      if (child.exitCode === null && child.signalCode === null) {
        signalGroup('SIGTERM');
        await Promise.race([
          new Promise((resolve) => child.once('exit', resolve)),
          sleep(2000),
        ]);
      }
      // Escalate to the whole group if Chrome/helpers did not exit.
      if (child.exitCode === null && child.signalCode === null) {
        signalGroup('SIGKILL');
        await sleep(300);
      }
      rmSync(userDataDir, { recursive: true, force: true });
    },
  };
  child.on('exit', (code, signal) => {
    chromeHandle.exitInfo = { code, signal };
  });

  let versionInfo;
  try {
    versionInfo = await waitForDevToolsHttp(port, child);
  } catch (err) {
    await chromeHandle.close();
    throw new Error(
      `Chrome DevTools unavailable: ${err.message}; spawnError=${chromeHandle.spawnError?.message ?? 'none'}; stderr tail: ${stderr.slice(-600)}`,
    );
  }

  const targets = await fetch(`http://127.0.0.1:${port}/json/list`).then((r) => r.json());
  const pageTarget =
    targets.find((t) => t.type === 'page' && t.webSocketDebuggerUrl) ??
    targets.find((t) => t.webSocketDebuggerUrl);
  if (!pageTarget) {
    await chromeHandle.close();
    throw new Error('No Chrome page target with a WebSocket debugger URL');
  }

  const client = connectCdp(pageTarget.webSocketDebuggerUrl);
  await client.ready();
  await client.send('Page.enable');
  await client.send('Runtime.enable');

  return {
    ...chromeHandle,
    cdp: client,
    browserVersion: versionInfo.Browser,
    async navigate(url, { waitLoad = true, timeoutMs = 20000 } = {}) {
      const loaded = new Promise((resolve) => {
        const onEvent = (method) => {
          if (method === 'Page.loadEventFired') {
            client.offEvent(onEvent);
            resolve();
          }
        };
        client.onEvent(onEvent);
      });
      await client.send('Page.navigate', { url });
      if (waitLoad) {
        await Promise.race([
          loaded,
          sleep(timeoutMs).then(() => {
            throw new Error(`Navigation to ${url} timed out after ${timeoutMs}ms`);
          }),
        ]);
        // Let the inline script and layout settle after load.
        await sleep(50);
      }
    },
    async evaluate(expression, options = {}) {
      const result = await client.send('Runtime.evaluate', {
        expression,
        awaitPromise: options.awaitPromise ?? true,
        returnByValue: true,
      });
      if (result.exceptionDetails) {
        const detail = result.exceptionDetails;
        const text =
          detail.exception?.description ?? detail.text ?? JSON.stringify(detail);
        throw new Error(`Page evaluation failed: ${text}`);
      }
      return result.result?.value;
    },
    async closeAll() {
      try {
        client.close();
      } catch {
        /* ignore */
      }
      await chromeHandle.close();
    },
  };
}

function connectCdp(wsUrl) {
  const ws = new WebSocket(wsUrl);
  let nextId = 1;
  const pending = new Map();
  const eventListeners = new Set();

  const ready = new Promise((resolve, reject) => {
    ws.addEventListener('open', () => resolve());
    ws.addEventListener('error', () => reject(new Error(`CDP WebSocket error for ${wsUrl}`)));
  });

  ws.addEventListener('message', (event) => {
    let message;
    try {
      message = JSON.parse(typeof event.data === 'string' ? event.data : event.data.toString());
    } catch {
      return;
    }
    if (message.id && pending.has(message.id)) {
      const { resolve, reject } = pending.get(message.id);
      pending.delete(message.id);
      if (message.error) reject(new Error(`CDP error: ${message.error.message}`));
      else resolve(message.result);
      return;
    }
    if (message.method) {
      for (const listener of eventListeners) {
        try {
          listener(message.method, message.params);
        } catch {
          /* listener errors must not break the socket */
        }
      }
    }
  });

  return {
    async ready() {
      await ready;
    },
    send(method, params = {}) {
      const id = (nextId += 1);
      const payload = { id, method, params };
      const promise = new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
      ws.send(JSON.stringify(payload));
      return promise;
    },
    onEvent(listener) {
      eventListeners.add(listener);
    },
    offEvent(listener) {
      eventListeners.delete(listener);
    },
    close() {
      try {
        ws.close();
      } catch {
        /* ignore */
      }
    },
  };
}
