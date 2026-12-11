/**
 * Real-browser end-to-end test.
 *
 * Launches the locally installed Google Chrome in headless mode with the
 * DevTools protocol, drives the demo page over CDP, and measures the actual
 * bytes transferred for the two public manifests and the shared cover.
 *
 * Everything is localhost/file-content only; no external network is used.
 */
import { test, before, after } from 'node:test';import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { createServer } from '../server.js';
import {
  FORBIDDEN_MARKERS,
  FORBIDDEN_NAMESPACES,
  PUBLIC_BUDGET_BYTES,
  MANIFEST_BYTES,
  COVER_BYTES,
  countForbiddenMarkers,
} from '../lib/contract.mjs';
import { ensureAssets } from './_assets.js';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

const CHROME_CANDIDATES = [
  process.env.CHROME_PATH,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
].filter(Boolean);

function findChrome() {
  for (const candidate of CHROME_CANDIDATES) {
    if (existsSync(candidate)) return candidate;
  }
  return null;
}

// ---------------------------------------------------------------------------
// Tiny CDP client over the global WebSocket (Node >= 22).
// ---------------------------------------------------------------------------
class Cdp {
  #ws;
  #id = 0;
  #pending = new Map();
  #listeners = new Map();

  static async connect(url) {
    const client = new Cdp();
    client.#ws = new WebSocket(url);
    await new Promise((resolve, reject) => {
      client.#ws.addEventListener('open', resolve, { once: true });
      client.#ws.addEventListener('error', () => {
        reject(new Error(`WebSocket error connecting to ${url}`));
      }, { once: true });
    });
    client.#ws.addEventListener('message', (event) => client.#onMessage(event));
    return client;
  }

  #onMessage(event) {
    const message = JSON.parse(event.data);
    if (message.id !== undefined) {
      const pending = this.#pending.get(message.id);
      if (!pending) return;
      this.#pending.delete(message.id);
      if (message.error) pending.reject(new Error(`${message.error.message} (${pending.method})`));
      else pending.resolve(message.result);
      return;
    }
    const key = `${message.sessionId ?? ''}:${message.method}`;
    for (const listener of this.#listeners.get(key) ?? []) listener(message.params);
  }

  send(method, params = {}, sessionId) {
    const id = ++this.#id;
    const payload = { id, method, params };
    if (sessionId) payload.sessionId = sessionId;
    const promise = new Promise((resolve, reject) => {
      this.#pending.set(id, { resolve, reject, method });
      this.#ws.send(JSON.stringify(payload));
    });
    return promise;
  }

  on(method, listener, sessionId) {
    const key = `${sessionId ?? ''}:${method}`;
    if (!this.#listeners.has(key)) this.#listeners.set(key, new Set());
    this.#listeners.get(key).add(listener);
    return () => this.#listeners.get(key)?.delete(listener);
  }

  close() {
    this.#ws.close();
  }
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function waitFor(predicate, { timeout = 15000, interval = 50, label = 'condition' } = {}) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    const value = await predicate();
    if (value) return value;
    await sleep(interval);
  }
  throw new Error(`timed out waiting for ${label}`);
}

let chromePath;
let browser;
let sessionId;
let server;
let baseUrl;
let profileDir;
let chromeRef;

before(async () => {
  await ensureAssets();
  chromePath = findChrome();
  if (!chromePath) throw new Error('no local Chrome/Chromium found; set CHROME_PATH');

  server = createServer();
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  baseUrl = `http://127.0.0.1:${server.address().port}`;

  profileDir = await mkdtemp(path.join(os.tmpdir(), 'proof-pack-chrome-'));
  const chrome = spawn(chromePath, [
    '--headless=new',
    '--remote-debugging-port=0',
    `--user-data-dir=${profileDir}`,
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-component-update',
    '--disable-sync',
    '--disable-gpu',
    '--disable-dev-shm-usage',
    '--mute-audio',
    'about:blank',
  ], { stdio: ['ignore', 'pipe', 'pipe'] });

  chrome.on('error', (error) => {
    throw error;
  });

  const portFile = path.join(profileDir, 'DevToolsActivePort');
  const content = await waitFor(async () => {
    try {
      return await readFile(portFile, 'utf8');
    } catch {
      return null;
    }
  }, { label: 'Chrome DevToolsActivePort' });
  const [portLine, browserPath] = content.split('\n').map((line) => line.trim());
  if (!portLine || !browserPath) {
    throw new Error(`unexpected DevToolsActivePort contents: ${JSON.stringify(content)}`);
  }
  const browserWs = `ws://127.0.0.1:${portLine}${browserPath}`;

  browser = await Cdp.connect(browserWs);
  chromeRef = chrome;
});

after(async () => {
  try {
    browser?.close();
    if (chromeRef) {
      chromeRef.kill('SIGKILL');
      await Promise.race([once(chromeRef, 'exit'), sleep(3000)]);
    }
  } finally {
    if (server) {
      server.closeAllConnections?.();
      server.close();
      await Promise.race([once(server, 'close'), sleep(3000)]);
    }
    if (profileDir) await rm(profileDir, { recursive: true, force: true }).catch(() => {});
  }
});

async function openPage() {
  const { targetId } = await browser.send('Target.createTarget', { url: 'about:blank' });
  const attached = await browser.send('Target.attachToTarget', { targetId, flatten: true });
  sessionId = attached.sessionId;
  await browser.send('Page.enable', {}, sessionId);
  await browser.send('Runtime.enable', {}, sessionId);
  await browser.send('Network.enable', {}, sessionId);
  await browser.send('Log.enable', {}, sessionId);
  return targetId;
}

async function evaluate(expression) {
  const result = await Promise.race([
    browser.send('Runtime.evaluate', {
      expression,
      returnByValue: true,
      awaitPromise: true,
      userGesture: true,
    }, sessionId),
    sleep(30000).then(() => { throw new Error('Runtime.evaluate timed out'); }),
  ]);
  if (result.exceptionDetails) {
    throw new Error(`page error: ${result.exceptionDetails.text} ${result.exceptionDetails.exception?.description ?? ''}`);
  }
  return result.result.value;
}

test('browser: cold load, locale switch, race, and 5120-byte budget', async () => {
  await openPage();

  const transfers = new Map();
  const headerBytes = new Map();
  const wireBytes = new Map();
  const requestUrl = new Map();
  const pathOf = (url) => new URL(url).pathname;
  browser.on('Network.requestWillBeSent', (params) => {
    requestUrl.set(params.requestId, pathOf(params.request.url));
  }, sessionId);
  browser.on('Network.responseReceived', (params) => {
    const pathname = pathOf(params.response.url);
    // Headers are not part of the response *body* budget.
    const size = (params.response.headersSize ?? 0);
    headerBytes.set(pathname, (headerBytes.get(pathname) ?? 0) + size);
  }, sessionId);
  browser.on('Network.loadingFinished', (params) => {
    const pathname = requestUrl.get(params.requestId);
    if (!pathname) return;
    wireBytes.set(pathname, (wireBytes.get(pathname) ?? 0) + params.encodedDataLength);
  }, sessionId);
  browser.on('Network.dataReceived', (params) => {
    const pathname = requestUrl.get(params.requestId);
    if (!pathname) return;
    // dataLength is the decoded body length actually delivered.
    transfers.set(pathname, (transfers.get(pathname) ?? 0) + params.dataLength);
  }, sessionId);

  await browser.send('Page.navigate', { url: `${baseUrl}/` }, sessionId);
  await waitFor(() => evaluate('document.readyState === "complete"'), { label: 'page load' });
  await waitFor(() => evaluate('Boolean(window.__proofPack)'), { label: 'app boot' });

  assert.equal(await evaluate('document.querySelector("[data-role=status]").textContent.trim()'),
    'Choose a language.', 'no locale is applied before a click');

  // --- cold English load -------------------------------------------------
  await evaluate('document.querySelector("[data-locale-option=en]").click()');
  await waitFor(async () => (await evaluate('window.__proofPack.selection.state.locale')) === 'en',
    { label: 'en applied' });

  assert.equal(await evaluate('window.__proofPack.selection.state.downloadFilename'), 'proof-pack-en.html');
  assert.equal(await evaluate('document.querySelector("[data-role=download]").download'), 'proof-pack-en.html');
  assert.match(await evaluate('document.querySelector("[data-role=download]").href'), /^blob:/);
  assert.equal(await evaluate('document.querySelector("[data-role=locale]").textContent'), 'en');

  // Preview iframe: sandboxed srcdoc iframes are out-of-process, so probe the
  // iframe target directly instead of reaching into it from the parent.
  await waitFor(async () => {
    const targets = await browser.send('Target.getTargets');
    return (targets.targetInfos ?? []).some((t) => t.type === 'iframe' && t.url === 'about:srcdoc');
  }, { label: 'preview iframe target' });

  const { targetInfos } = await browser.send('Target.getTargets');
  const iframeTarget = targetInfos.find((t) => t.type === 'iframe' && t.url === 'about:srcdoc');
  const iframeAttach = await browser.send('Target.attachToTarget', {
    targetId: iframeTarget.targetId,
    flatten: true,
  });
  await waitFor(async () => {
    const probe = await browser.send('Runtime.evaluate', {
      expression: `(() => { const i = document.querySelector('img');
        return Boolean(i && i.complete && i.naturalWidth === 64); })()`,
      returnByValue: true,
    }, iframeAttach.sessionId);
    return probe.result.value === true;
  }, { label: 'preview iframe cover decoded' });

  const iframeProbe = await browser.send('Runtime.evaluate', {
    expression: `(() => {
      const img = document.querySelector('img');
      return { lang: document.documentElement.lang, w: img.naturalWidth,
        h: img.naturalHeight, src: img.src.slice(0, 22),
        text: document.documentElement.outerHTML };
    })()`,
    returnByValue: true,
  }, iframeAttach.sessionId);
  assert.equal(iframeProbe.result.value.lang, 'en');
  assert.equal(iframeProbe.result.value.w, 64);
  assert.equal(iframeProbe.result.value.src, 'data:image/png;base64,');
  assert.equal(countForbiddenMarkers(iframeProbe.result.value.text), 0);
  await browser.send('Target.detachFromTarget', { sessionId: iframeAttach.sessionId });

  const enHtml = await evaluate('window.__proofPack.selection.state.downloadHtml');
  assert.match(enHtml, /<html lang="en">/);
  assert.equal(countForbiddenMarkers(enHtml), 0);

  // --- switch to French, then race back to English ----------------------
  await evaluate(`(() => {
    const input = document.querySelector('[data-role=delay-fr]');
    input.value = '900';
    input.dispatchEvent(new Event('input', { bubbles: true }));
  })()`);

  // Fire French (slow) then English (fast) before French can land. The calls
  // are intentionally not awaited, otherwise there is no overlap.
  await evaluate('(() => { window.__proofPack.select("fr"); return true; })()');
  await sleep(40);
  const overlapping = await evaluate('window.__proofPack.selection.state.pending');
  assert.equal(overlapping, true, 'French request must still be in flight');
  await evaluate('window.__proofPack.select("en")');

  // While French is still in flight, English must already be shown.
  assert.equal(await evaluate('window.__proofPack.selection.state.locale'), 'en');

  // Let the late French response arrive and be discarded.
  await sleep(1400);

  const afterRace = await evaluate(`(() => {
    const s = window.__proofPack.selection.state;
    return { locale: s.locale, file: s.downloadFilename, stale: s.staleIgnored,
      link: document.querySelector('[data-role=download]').download,
      href: document.querySelector('[data-role=download]').href,
      html: s.downloadHtml };
  })()`);

  assert.equal(afterRace.locale, 'en', 'late French response must not take over');
  assert.equal(afterRace.file, 'proof-pack-en.html');
  assert.equal(afterRace.link, 'proof-pack-en.html', 'download attribute must stay English');
  assert.ok(afterRace.stale >= 1, 'the late response must be recorded as stale');
  assert.match(afterRace.html, /<html lang="en">/);
  assert.equal(countForbiddenMarkers(afterRace.html), 0);

  // --- public surfaces carry zero internal markers ----------------------
  const pageText = await evaluate('document.body.innerText + document.documentElement.outerHTML');
  assert.equal(countForbiddenMarkers(pageText), 0, 'rendered page leaks a marker');
  for (const namespace of FORBIDDEN_NAMESPACES) {
    assert.ok(!pageText.includes(namespace), `rendered page leaks ${namespace}`);
  }

  // --- actual network transfer accounting -------------------------------
  const manifestEn = '/data/en.json';
  const manifestFr = '/data/fr.json';
  const cover = '/assets/cover.bin';

  const bytes = {
    en: transfers.get(manifestEn) ?? 0,
    fr: transfers.get(manifestFr) ?? 0,
    cover: transfers.get(cover) ?? 0,
  };
  assert.equal(bytes.en, MANIFEST_BYTES, 'en manifest body transferred once');
  assert.equal(bytes.fr, MANIFEST_BYTES, 'fr manifest body transferred once');
  assert.equal(bytes.cover, COVER_BYTES, 'shared cover body transferred once');
  assert.equal(bytes.en + bytes.fr + bytes.cover, 5120);
  assert.equal(PUBLIC_BUDGET_BYTES, 5120);
  // Cross-check against bytes on the wire: it must be at least the bodies
  // (headers add a little) but never a second copy of any body.
  const wireTotal = (wireBytes.get(manifestEn) ?? 0)
    + (wireBytes.get(manifestFr) ?? 0)
    + (wireBytes.get(cover) ?? 0);
  assert.ok(wireTotal >= 5120, `wire total ${wireTotal} must cover the bodies`);
  assert.ok(wireTotal < 5120 * 2, `wire total ${wireTotal} must not double-count bodies`);

  // Switching back and forth again must add nothing (cache + dedupe).
  await evaluate(`(() => {
    const input = document.querySelector('[data-role=delay-fr]');
    input.value = '0';
    input.dispatchEvent(new Event('input', { bubbles: true }));
  })()`);
  await evaluate('window.__proofPack.select("fr")');
  await waitFor(async () => (await evaluate('window.__proofPack.selection.state.locale')) === 'fr',
    { label: 'fr applied' });
  await evaluate('window.__proofPack.select("en")');
  await waitFor(async () => (await evaluate('window.__proofPack.selection.state.locale')) === 'en',
    { label: 'en applied again' });

  const budgetAfter = await evaluate('window.__proofPack.loader.usage().totalBytes');
  assert.equal(budgetAfter, 5120, 'warm switching must stay at 5120 bytes');
  assert.equal((transfers.get(manifestEn) ?? 0), MANIFEST_BYTES, 'no refetch of en manifest');
  assert.equal((transfers.get(manifestFr) ?? 0), MANIFEST_BYTES, 'no refetch of fr manifest');
  assert.equal((transfers.get(cover) ?? 0), COVER_BYTES, 'no refetch of cover');
});

test('browser: the offline copy opens standalone with all network blocked', async () => {
  const downloadHtml = await evaluate('window.__proofPack.selection.state.downloadHtml');
  assert.ok(downloadHtml.length > 0);

  // Drop the demo shell entirely and block every http(s) URL. If the offline
  // copy needed a server, the image would fail to decode. (data: URIs are not
  // network requests and must still work.)
  await browser.send('Network.setBlockedURLs', { urls: ['http://*', 'https://*'] }, sessionId);
  const { frameTree } = await browser.send('Page.getFrameTree', {}, sessionId);
  await browser.send('Page.setDocumentContent', {
    frameId: frameTree.frame.id,
    html: downloadHtml,
  }, sessionId);

  await waitFor(async () => await evaluate(`(() => {
    const img = document.querySelector('img');
    if (!img) return false;
    if (img.complete && img.naturalWidth === 64 && img.naturalHeight === 64) return true;
    return Boolean(img.complete && img.naturalWidth > 0);
  })()`), { label: 'standalone cover decoded' });

  const standalone = await evaluate(`(() => {
    const img = document.querySelector('img');
    return {
      lang: document.documentElement.lang,
      srcPrefix: img.src.slice(0, 22),
      width: img.naturalWidth,
      height: img.naturalHeight,
      hasScript: document.querySelectorAll('script').length,
      links: [...document.querySelectorAll('link')].length,
      absoluteRefs: [...document.querySelectorAll('[src],[href]')]
        .map((el) => el.getAttribute('src') ?? el.getAttribute('href'))
        .filter((v) => v && !v.startsWith('data:') && !v.startsWith('#')),
      text: document.documentElement.outerHTML,
    };
  })()`);

  assert.equal(standalone.lang, 'en');
  assert.equal(standalone.srcPrefix, 'data:image/png;base64,');
  assert.equal(standalone.width, 64);
  assert.equal(standalone.height, 64);
  assert.equal(standalone.hasScript, 0, 'offline copy must not need scripts');
  assert.equal(standalone.links, 0, 'offline copy must not load stylesheets');
  assert.deepEqual(standalone.absoluteRefs, [], 'offline copy must reference nothing external');
  assert.equal(countForbiddenMarkers(standalone.text), 0, 'offline copy leaks a marker');

  // It must also work as a real file:// document, not just via setDocumentContent.
  const filePath = path.join(profileDir, 'offline-copy.html');
  await writeFile(filePath, downloadHtml, 'utf8');
  await browser.send('Network.setBlockedURLs', { urls: [] }, sessionId);
  const { targetId } = await browser.send('Target.createTarget', { url: 'about:blank' });
  const attached = await browser.send('Target.attachToTarget', { targetId, flatten: true });
  const fileSession = attached.sessionId;
  await browser.send('Page.enable', {}, fileSession);
  await browser.send('Runtime.enable', {}, fileSession);
  await browser.send('Page.navigate', { url: `file://${filePath}` }, fileSession);
  await waitFor(async () => {
    const result = await browser.send('Runtime.evaluate', {
      expression: `(() => { const i = document.querySelector('img');
        return Boolean(i && i.complete && i.naturalWidth === 64); })()`,
      returnByValue: true,
    }, fileSession);
    return result.result.value === true;
  }, { label: 'file:// offline copy cover' });

  const fileCheck = await browser.send('Runtime.evaluate', {
    expression: `({ lang: document.documentElement.lang,
      href: document.querySelector('[data-locale], .kicker')?.textContent ?? '',
      markers: document.documentElement.outerHTML })`,
    returnByValue: true,
  }, fileSession);
  assert.equal(fileCheck.result.value.lang, 'en');
  assert.equal(countForbiddenMarkers(fileCheck.result.value.markers), 0);

  await browser.send('Target.closeTarget', { targetId });
});

test('browser: staff routes are unreachable from the page', async () => {
  // Reset to a fresh page with network unblocked.
  await browser.send('Network.setBlockedURLs', { urls: [] }, sessionId);
  const result = await evaluate(`(async () => {
    const paths = ['/staff/cover.bin', '/staff/page.html', '/fixtures/internal-staff/cover.bin'];
    const out = [];
    for (const p of paths) {
      const r = await fetch(p, { cache: 'no-store' });
      const text = await r.text();
      out.push({ p, status: r.status, markers: (text.match(/INTERNAL-STAFF-ONLY/g) || []).length });
    }
    return out;
  })()`);
  for (const entry of result) {
    assert.equal(entry.status, 404, `${entry.p} must 404`);
    assert.equal(entry.markers, 0, `${entry.p} leaked a marker`);
  }
  assert.ok(FORBIDDEN_MARKERS.length > 0);
});
