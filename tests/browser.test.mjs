/* Browser-level verification, run with `node --test tests/browser.test.mjs`.
 *
 * Drives a real headless Chrome against the real local server over the CDP
 * WebSocket endpoint (no external packages, no network access beyond
 * 127.0.0.1). Skips cleanly if Chrome is not installed.
 */

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import { startServer } from '../server.mjs';

const CHROME_CANDIDATES = [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

class Cdp {
  constructor(ws) {
    this.ws = ws;
    this.nextId = 1;
    this.pending = new Map();
    ws.addEventListener('message', (event) => {
      const message = JSON.parse(event.data);
      if (message.id != null && this.pending.has(message.id)) {
        const { resolve, reject } = this.pending.get(message.id);
        this.pending.delete(message.id);
        if (message.error) reject(new Error(message.error.message));
        else resolve(message.result);
      }
    });
  }

  send(method, params = {}) {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
      setTimeout(() => {
        if (this.pending.has(id)) {
          this.pending.delete(id);
          reject(new Error(`CDP ${method} timed out`));
        }
      }, 15000);
    });
  }

  async evaluate(expression) {
    const result = await this.send('Runtime.evaluate', { expression, returnByValue: true });
    if (result.exceptionDetails) {
      const detail = result.exceptionDetails.exception?.description ?? result.exceptionDetails.text;
      throw new Error(detail);
    }
    return result.result.value;
  }

  async poll(expression, { timeout = 30000, interval = 120 } = {}) {
    const started = Date.now();
    let last;
    while (Date.now() - started < timeout) {
      last = await this.evaluate(expression);
      if (last) return last;
      await wait(interval);
    }
    throw new Error(`timed out polling: ${expression} (last=${JSON.stringify(last)})`);
  }

  close() {
    try {
      this.ws.close();
    } catch {
      /* already closed */
    }
  }
}

async function openCdp(wsUrl) {
  const ws = new WebSocket(wsUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener('open', resolve, { once: true });
    ws.addEventListener('error', reject, { once: true });
  });
  const cdp = new Cdp(ws);
  await cdp.send('Runtime.enable');
  await cdp.send('Page.enable');
  return cdp;
}

const chromePath = CHROME_CANDIDATES.find((path) => existsSync(path));

test('browser end-to-end: stale annotation cannot repaint the new slide', { skip: !chromePath && 'Chrome not installed' }, async () => {
  const app = await startServer({ port: 0 });
  const profileDir = await mkdtemp(join(tmpdir(), 'slice-chrome-'));
  let chrome;
  let stderr = '';
  const cdpClients = [];

  try {
    chrome = spawn(
      chromePath,
      [
        '--headless=new',
        '--disable-gpu',
        '--no-first-run',
        '--no-default-browser-check',
        '--disable-extensions',
        '--disable-background-networking',
        `--user-data-dir=${profileDir}`,
        '--remote-debugging-port=0',
        '--remote-allow-origins=*',
        'about:blank',
      ],
      { stdio: ['ignore', 'pipe', 'pipe'] },
    );
    chrome.stderr.on('data', (chunk) => {
      stderr += chunk.toString();
    });

    let wsUrl;
    const started = Date.now();
    while (!wsUrl && Date.now() - started < 20000) {
      const match = stderr.match(/DevTools listening on (ws:\/\/[^\s]+)/);
      if (match) wsUrl = match[1];
      else await wait(120);
    }
    assert.ok(wsUrl, `Chrome debug URL was not announced:\n${stderr.slice(0, 500)}`);
    const debugPort = new URL(wsUrl).port;

    async function newTab(path) {
      const target = await (
        await fetch(
          `http://127.0.0.1:${debugPort}/json/new?${encodeURIComponent(`${app.url}${path}`)}`,
          { method: 'PUT' },
        )
      ).json();
      const cdp = await openCdp(target.webSocketDebuggerUrl);
      cdpClients.push(cdp);
      await cdp.poll(`document.readyState === 'complete'`);
      return cdp;
    }

    // 1) The in-browser self-check page drives the real Projector against the
    //    real chunked HTTP endpoint.
    const checkTab = await newTab('/tests.html');
    const summaryJson = await checkTab.poll(
      `window.__browserTestSummary ? JSON.stringify(window.__browserTestSummary) : ''`,
      { timeout: 40000 },
    );
    const summary = JSON.parse(summaryJson);
    if (summary.failed > 0) {
      const detail = await checkTab.evaluate(
        `Array.from(document.querySelectorAll('.result')).map(r => r.className + ' :: ' + r.textContent.trim()).join('\\n')`,
      );
      console.log(detail);
    }
    assert.equal(summary.failed, 0, `in-browser self-check failed: ${summaryJson}`);

    // 2) Drive the actual projector UI.
    const ui = await newTab('/');
    await ui.poll(`window.__projector && window.__projector.activeSession()?.usable === true`);

    const annotations = await (await fetch(`${app.url}/api/annotations`)).json();
    const newFirst = annotations['new-slide'].firstSentence;
    const newLast = annotations['new-slide'].lastSentence;
    const oldFirst = annotations['old-slide'].firstSentence;
    const oldLast = annotations['old-slide'].lastSentence;

    await fetch(`${app.url}/api/reset`, { method: 'POST' });
    await ui.evaluate(`window.__projector.goTo('old-slide')`);
    await ui.poll(`window.__projector.activeSession()?.usable === true`);
    assert.equal(
      await ui.evaluate(`document.querySelector('#caption-first').textContent`),
      oldFirst,
      'old slide shows its own first sentence',
    );

    // Flip while the old annotation is readable on the connection.
    await ui.evaluate(`window.__projector.goTo('new-slide')`);
    await ui.poll(`window.__projector.activeSession()?.usable === true`);
    assert.equal(
      await ui.evaluate(`document.querySelector('#caption-first').textContent`),
      newFirst,
      'new slide shows the new first sentence',
    );
    assert.equal(await ui.evaluate(`document.querySelector('#stage').dataset.slide`), 'new-slide');
    await ui.poll(`window.__projector.activeSession()?.status === 'complete'`);
    assert.equal(
      await ui.evaluate(`document.querySelector('#caption-last').textContent`),
      newLast,
      'new slide shows the new last sentence',
    );

    const gates = await (await fetch(`${app.url}/api/gate`)).json();
    assert.equal(gates.gates['old-slide'], false, 'old tail is still gated');

    await fetch(`${app.url}/api/gate/old-slide/release`, { method: 'POST' });
    await wait(250);
    assert.equal(
      await ui.evaluate(`document.querySelector('#caption-first').textContent`),
      newFirst,
      'old tail release does not rewrite the first caption',
    );
    assert.equal(
      await ui.evaluate(`document.querySelector('#caption-last').textContent`),
      newLast,
      'old tail release does not rewrite the last caption',
    );

    const stats = await (await fetch(`${app.url}/api/stats`)).json();
    const oldRecord = stats.requests.find((r) => r.slide === 'old-slide');
    const oldTotal = (oldRecord?.headBytes ?? 0) + (oldRecord?.tailBytes ?? 0);
    assert.ok(oldTotal <= 512, `old reader received ${oldTotal} bytes, expected <= 512`);
    assert.equal(oldRecord?.completed, false, 'aborted old request never completed');

    // Back to the original slide: re-opens independently.
    await fetch(`${app.url}/api/reset`, { method: 'POST' });
    await ui.evaluate(`window.__projector.goTo('new-slide')`);
    await ui.poll(`window.__projector.activeSession()?.usable === true`);
    await ui.evaluate(`window.__projector.goTo('old-slide')`);
    await ui.poll(`window.__projector.activeSession()?.usable === true`);
    assert.equal(
      await ui.evaluate(`document.querySelector('#caption-first').textContent`),
      oldFirst,
      'returning to the old slide re-opens it',
    );
    await fetch(`${app.url}/api/gate/old-slide/release`, { method: 'POST' });
    await ui.poll(`window.__projector.activeSession()?.status === 'complete'`);
    assert.equal(
      await ui.evaluate(`document.querySelector('#caption-last').textContent`),
      oldLast,
      're-opened old slide can finish',
    );

    // 3) Performance: navigation to a usable picture should be within one frame
    //    budget plus network hop; assert it is bounded and well under 2s.
    const usableMs = await ui.evaluate(`
      (() => {
        const s = window.__projector.activeSession();
        return s && s.usableAt ? Math.round(s.usableAt - s.startedAt) : null;
      })()
    `);
    assert.ok(typeof usableMs === 'number' && usableMs < 2000, `usable in ${usableMs}ms`);
  } finally {
    for (const cdp of cdpClients) cdp.close();
    if (chrome) chrome.kill('SIGKILL');
    await app.close();
    await rm(profileDir, { recursive: true, force: true }).catch(() => {});
  }
});
