/**
 * tools/browser-harness.mjs — reusable headless-Chrome harness for the browser
 * suite. Uses the Chrome DevTools Protocol over a raw WebSocket (Node 20+ has
 * a global WebSocket; no dependencies, no network installs):
 *   1. start tools/serve.mjs on an ephemeral localhost port;
 *   2. launch real headless Chrome with --remote-debugging-port on an ephemeral
 *      port and open tests/browser-tests.html;
 *   3. poll Runtime.evaluate for window.__TEST_REPORT__ (real wall-clock timers,
 *      so performance measurements are genuine);
 *   4. collect console/exception events for diagnostics, then shut down.
 *
 * Used by tools/run-browser-tests.mjs (CLI) and tests/browser.e2e.test.mjs.
 */

import { spawn, spawnSync } from 'node:child_process';
import { mkdir, writeFile } from 'node:fs/promises';
import net from 'node:net';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export const WORKSPACE_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
export const REPORT_PATH = join(WORKSPACE_ROOT, 'tests', '.last-report.json');
export const PROFILE_DIR = join(WORKSPACE_ROOT, '.chrome-profile-test');

export const REPORT_WAIT_MS = 150_000;
export const LAUNCH_WAIT_MS = 20_000;

export function findChrome(explicitBin = process.env.CHROME_BIN) {
  if (explicitBin) return explicitBin;
  const candidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/Applications/Brave Browser.app/Contents/MacOS/Brave Browser',
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/usr/local/bin/chromium',
    '/opt/homebrew/bin/chromium',
    'google-chrome',
    'google-chrome-stable',
    'chromium',
    'chromium-browser',
    '/Program Files/Google/Chrome/Application/chrome.exe',
    '/Program Files (x86)/Google/Chrome/Application/chrome.exe',
  ];
  for (const c of candidates) {
    const probe = spawnSync(c, ['--version'], { encoding: 'utf8', timeout: 8000 });
    if (!probe.error && probe.status === 0) return c;
  }
  return null;
}

export function chromeVersion(chromeBin) {
  const probe = spawnSync(chromeBin, ['--version'], { encoding: 'utf8', timeout: 8000 });
  return (probe.stdout || probe.stderr || '').trim();
}

function freePort() {
  return new Promise((resolvePort, reject) => {
    const server = net.createServer();
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address();
      server.close(() => resolvePort(port));
    });
    server.on('error', reject);
  });
}

async function waitForHttp(url, deadlineMs, label) {
  const started = Date.now();
  let lastErr;
  while (Date.now() - started < deadlineMs) {
    try {
      const res = await fetch(url, { signal: AbortSignal.timeout(1500) });
      if (res.ok) return res;
      lastErr = new Error(`HTTP ${res.status}`);
    } catch (err) {
      lastErr = err;
    }
    await new Promise((r) => setTimeout(r, 120));
  }
  throw new Error(`${label} not ready within ${deadlineMs}ms: ${lastErr?.message ?? lastErr}`);
}

function startStaticServer(port) {
  const server = spawn(process.execPath, [join(WORKSPACE_ROOT, 'tools', 'serve.mjs'), String(port)], {
    cwd: WORKSPACE_ROOT,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let log = '';
  server.stdout.on('data', (c) => { log += c.toString(); });
  server.stderr.on('data', (c) => { log += c.toString(); });
  return { server, getLog: () => log };
}

function launchChrome(chromeBin, cdpPort, pageUrl) {
  const args = [
    '--headless',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-sync',
    '--disable-component-update',
    '--disable-dev-shm-usage',
    `--user-data-dir=${PROFILE_DIR}`,
    '--window-size=1280,900',
    '--remote-debugging-address=127.0.0.1',
    `--remote-debugging-port=${cdpPort}`,
    pageUrl,
  ];
  const child = spawn(chromeBin, args, { cwd: WORKSPACE_ROOT, stdio: ['ignore', 'pipe', 'pipe'] });
  let stderr = '';
  child.stderr.on('data', (c) => {
    stderr += c.toString();
    if (stderr.length > 20_000) stderr = stderr.slice(-20_000);
  });
  return { child, getStderr: () => stderr };
}

/** Minimal CDP RPC client over a page-level WebSocket. */
class CdpClient {
  constructor(wsUrl, diagnostics) {
    this.wsUrl = wsUrl;
    this.diag = diagnostics;
    this.ws = null;
    this.nextId = 0;
    this.pending = new Map();
    this.closed = false;
  }

  connect() {
    return new Promise((resolve, reject) => {
      const ws = new WebSocket(this.wsUrl);
      this.ws = ws;
      const timer = setTimeout(() => reject(new Error('CDP WebSocket open timeout')), 15_000);
      ws.addEventListener('open', () => { clearTimeout(timer); resolve(); });
      ws.addEventListener('error', (err) => {
        clearTimeout(timer);
        if (!this.ws?.readyState || this.ws.readyState === WebSocket.CONNECTING) {
          reject(new Error(`CDP WebSocket error: ${err?.message ?? 'unknown'}`));
        }
      });
      ws.addEventListener('message', (event) => this._onMessage(event.data));
      ws.addEventListener('close', () => { this.closed = true; });
    });
  }

  _onMessage(raw) {
    let msg;
    try { msg = JSON.parse(typeof raw === 'string' ? raw : raw.toString()); } catch { return; }
    if (msg.id && this.pending.has(msg.id)) {
      const { resolve, reject } = this.pending.get(msg.id);
      this.pending.delete(msg.id);
      if (msg.error) reject(new Error(`CDP ${msg.error.message ?? JSON.stringify(msg.error)}`));
      else resolve(msg.result);
      return;
    }
    if (msg.method === 'Runtime.consoleAPICalled') {
      const text = (msg.params.args ?? []).map((a) => (a.value !== undefined ? String(a.value) : a.description ?? a.type)).join(' ');
      if (text) this.diag.console.push(text.slice(0, 2000));
    } else if (msg.method === 'Runtime.exceptionThrown') {
      const details = msg.params.exceptionDetails;
      const text = details?.exception?.description ?? details?.text ?? 'exception';
      this.diag.exceptions.push(String(text).slice(0, 4000));
    }
  }

  send(method, params = {}) {
    const id = ++this.nextId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  async evaluateJson(expression) {
    const result = await this.send('Runtime.evaluate', {
      expression,
      returnByValue: true,
      awaitPromise: false,
    });
    return result?.result?.value ?? null;
  }

  close() {
    try { this.ws?.close(); } catch { /* ignore */ }
  }
}

async function waitForReport(cdp, diagnostics, timeoutMs) {
  const expression = 'window.__TEST_REPORT__ ? JSON.stringify(window.__TEST_REPORT__) : null';
  const started = Date.now();
  let lastPollError = null;
  while (Date.now() - started < timeoutMs) {
    if (diagnostics.chromeExited) {
      throw new Error(`Chrome exited before publishing a report.\nstderr tail:\n${diagnostics.chromeStderr()}\nconsole:\n${diagnostics.console.slice(-20).join('\n')}`);
    }
    try {
      const raw = await cdp.evaluateJson(expression);
      if (raw) {
        const report = JSON.parse(raw);
        if (report && report.tests && report.tests.length > 0) return report;
      }
    } catch (err) {
      lastPollError = err;
    }
    await new Promise((r) => setTimeout(r, 600));
  }
  throw new Error(`Timed out waiting for window.__TEST_REPORT__ after ${timeoutMs}ms. lastPollError=${lastPollError?.message ?? 'none'}\n`
    + `exceptions:\n${diagnostics.exceptions.slice(-10).join('\n')}\nconsole tail:\n${diagnostics.console.slice(-30).join('\n')}\nstderr tail:\n${diagnostics.chromeStderr()}`);
}

/**
 * Run the full browser suite end-to-end.
 * @param {object} [options]
 * @param {(line:string)=>void} [options.log]
 * @param {boolean} [options.writeReport=true]
 */
export async function runBrowserSuite(options = {}) {
  const { log = () => {}, writeReport = true } = options;
  const chromeBin = findChrome();
  if (!chromeBin) {
    throw new Error('No Chrome/Chromium/Edge browser found. Set CHROME_BIN to a browser executable.');
  }
  const version = chromeVersion(chromeBin);
  log(`Browser: ${chromeBin} (${version})`);

  const serverPort = await freePort();
  const cdpPort = await freePort();
  const staticServer = startStaticServer(serverPort);
  const chromeState = { handle: null };
  const diagnostics = {
    console: [],
    exceptions: [],
    chromeExited: false,
    chromeExit: null,
    chromeStderr: () => chromeState.handle?.getStderr?.() ?? '',
  };
  let chromeHandle = null;
  let cdp = null;

  const shutdown = () => {
    try { cdp?.close(); } catch { /* ignore */ }
    try { chromeHandle?.child.kill('SIGTERM'); } catch { /* ignore */ }
    try { staticServer.server.kill('SIGTERM'); } catch { /* ignore */ }
  };

  try {
    await waitForHttp(`http://127.0.0.1:${serverPort}/index.html`, LAUNCH_WAIT_MS, 'static server');
    const pageUrl = `http://127.0.0.1:${serverPort}/tests/browser-tests.html`;
    log(`Serving ${WORKSPACE_ROOT} at http://127.0.0.1:${serverPort}`);
    log(`Launching headless Chrome with CDP on port ${cdpPort}: ${pageUrl}`);

    chromeHandle = launchChrome(chromeBin, cdpPort, pageUrl);
    chromeState.handle = chromeHandle;
    chromeHandle.child.on('exit', (code, signal) => {
      diagnostics.chromeExited = true;
      diagnostics.chromeExit = { code, signal };
    });

    await waitForHttp(`http://127.0.0.1:${cdpPort}/json/version`, LAUNCH_WAIT_MS, 'Chrome DevTools endpoint');
    const targetsRes = await fetch(`http://127.0.0.1:${cdpPort}/json`, { signal: AbortSignal.timeout(5000) });
    const targets = await targetsRes.json();
    const pageTarget = targets.find((t) => t.type === 'page' && String(t.url).includes('browser-tests.html'))
      ?? targets.find((t) => t.type === 'page');
    if (!pageTarget?.webSocketDebuggerUrl) {
      throw new Error(`No page target with WebSocket URL in CDP targets: ${JSON.stringify(targets.map((t) => ({ type: t.type, url: t.url })))}`);
    }
    log(`CDP attached to page target: ${pageTarget.url}`);

    cdp = new CdpClient(pageTarget.webSocketDebuggerUrl, diagnostics);
    await cdp.connect();
    await cdp.send('Runtime.enable');
    await cdp.send('Log.enable').catch(() => { /* Log domain optional */ });

    const report = await waitForReport(cdp, diagnostics, REPORT_WAIT_MS);

    if (writeReport) {
      await mkdir(dirname(REPORT_PATH), { recursive: true });
      await writeFile(REPORT_PATH, `${JSON.stringify(report, null, 2)}\n`, 'utf8');
    }
    return {
      report,
      chromeBin,
      version,
      reportPath: REPORT_PATH,
      diagnostics: { console: diagnostics.console, exceptions: diagnostics.exceptions, chromeExit: diagnostics.chromeExit },
    };
  } finally {
    // Give Chrome a moment to flush, then ensure processes are gone.
    await new Promise((r) => setTimeout(r, 300));
    shutdown();
    await new Promise((r) => setTimeout(r, 500));
    try {
      if (chromeHandle && !chromeHandle.child.killed) chromeHandle.child.kill('SIGKILL');
    } catch { /* ignore */ }
    try { staticServer.server.kill('SIGKILL'); } catch { /* ignore */ }
  }
}

// Allow direct execution: `node tools/browser-harness.mjs` runs the suite and
// prints the same summary as the CLI wrapper.
if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  runBrowserSuite({ log: (line) => console.log(line) })
    .then(({ report, reportPath }) => {
      const failed = (report.tests ?? []).filter((t) => !t.ok);
      for (const t of report.tests ?? []) {
        console.log(`${t.ok ? 'PASS' : 'FAIL'}  ${t.name}  (${t.ms} ms)`);
        if (t.detail) console.log(`       ${String(t.detail).replace(/\n/g, ' | ').slice(0, 400)}`);
      }
      console.log(`\nSummary: ${report.summary.passed}/${report.summary.total} passed, ${report.summary.failed} failed; report ${reportPath}`);
      process.exit(report.summary.failed === 0 ? 0 : 1);
    })
    .catch((err) => {
      console.error('Browser harness failed:', err.message || err);
      process.exit(2);
    });
}
