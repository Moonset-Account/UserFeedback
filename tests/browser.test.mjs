/**
 * Headless-browser verification.
 *
 * Starts the same local static server used for manual browsing, opens the real
 * page in headless Chrome (localhost only), drives it through the page's own
 * delivery path, and checks both engine invariants and the rendered DOM.
 *
 * Requires a local Chrome/Chromium. No network access beyond 127.0.0.1.
 * Set CHROME_PATH to override the binary location.
 */
import { spawn } from 'node:child_process';
import { access, mkdtemp, readFile, rm } from 'node:fs/promises';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { extname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('..', import.meta.url));

const CHROME_CANDIDATES = [
  process.env.CHROME_PATH,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
].filter(Boolean);

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
};

async function findChrome() {
  for (const candidate of CHROME_CANDIDATES) {
    try {
      await access(candidate);
      return candidate;
    } catch {
      // try the next candidate
    }
  }
  throw new Error('no local Chrome/Chromium found; set CHROME_PATH');
}

function startServer() {
  const server = createServer(async (req, res) => {
    const path = (req.url || '/').split('?')[0];
    // Page assets live in public/ and are served from the root; the engine
    // module is imported as /src/reassembler.js and served from src/.
    const relative = path === '/'
      ? 'public/index.html'
      : path.startsWith('/src/')
        ? path.slice(1)
        : `public${path}`;
    if (!/^(public|src)\/[A-Za-z0-9._/-]+$/.test(relative) || relative.includes('..')) {
      res.writeHead(404, { 'Content-Type': 'text/plain' }).end('not found');
      return;
    }
    try {
      const body = await readFile(join(ROOT, relative));
      res.writeHead(200, {
        'Content-Type': MIME[extname(relative)] || 'application/octet-stream',
        'Cache-Control': 'no-store',
      });
      res.end(body);
    } catch {
      res.writeHead(404, { 'Content-Type': 'text/plain' }).end('not found');
    }
  });
  return new Promise((resolve) => {
    server.listen(0, '127.0.0.1', () => resolve({ server, port: server.address().port }));
  });
}

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitFor(fn, timeout = 20000, interval = 100) {
  const started = Date.now();
  for (;;) {
    try {
      const value = await fn();
      if (value) return value;
    } catch {
      // keep polling
    }
    if (Date.now() - started > timeout) throw new Error('timed out waiting for browser');
    await delay(interval);
  }
}

class Session {
  constructor(socket, sessionId) {
    this.socket = socket;
    this.sessionId = sessionId;
    this.seq = 0;
    this.waiters = new Map();
    socket.addEventListener('message', (event) => {
      const message = JSON.parse(event.data);
      const waiter = message.id !== undefined ? this.waiters.get(message.id) : null;
      if (!waiter) return;
      this.waiters.delete(message.id);
      if (message.error) waiter.reject(new Error(JSON.stringify(message.error)));
      else waiter.resolve(message.result);
    });
  }

  send(method, params = {}) {
    const id = ++this.seq;
    const payload = { id, method, params };
    if (this.sessionId) payload.sessionId = this.sessionId;
    return new Promise((resolve, reject) => {
      this.waiters.set(id, { resolve, reject });
      this.socket.send(JSON.stringify(payload));
    });
  }

  async evaluate(expression) {
    const response = await this.send('Runtime.evaluate', {
      expression,
      returnByValue: true,
      awaitPromise: true,
    });
    if (response.exceptionDetails) {
      const description =
        response.exceptionDetails.exception?.description || response.exceptionDetails.text;
      throw new Error(`page evaluation failed: ${description}`);
    }
    return response.result.value;
  }
}

const checks = [];
function check(name, ok, detail = '') {
  checks.push({ name, ok: !!ok, detail: String(detail) });
}

async function main() {
  const chromePath = await findChrome();
  const { server, port } = await startServer();
  const profile = await mkdtemp(join(tmpdir(), 'receipt-chrome-'));

  const chrome = spawn(
    chromePath,
    [
      '--headless=new',
      '--disable-gpu',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-extensions',
      '--disable-background-networking',
      '--disable-sync',
      '--disable-component-update',
      '--metrics-recording-only',
      '--remote-allow-origins=*',
      '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
      `--user-data-dir=${profile}`,
      '--remote-debugging-port=0',
      'about:blank',
    ],
    { stdio: ['ignore', 'ignore', 'pipe'] },
  );

  let chromeLog = '';
  chrome.stderr.on('data', (chunk) => {
    chromeLog += chunk.toString();
  });

  const cleanup = async () => {
    chrome.kill('SIGTERM');
    await new Promise((resolve) => {
      const timer = setTimeout(resolve, 2000);
      chrome.once('exit', () => {
        clearTimeout(timer);
        resolve();
      });
    });
    server.close();
    await rm(profile, { recursive: true, force: true });
  };

  try {
    const wsUrl = await waitFor(() => {
      const match = chromeLog.match(/DevTools listening on (ws:\/\/[^\s]+)/);
      return match && match[1];
    });

    const socket = new WebSocket(wsUrl);
    await new Promise((resolve, reject) => {
      socket.addEventListener('open', resolve, { once: true });
      socket.addEventListener('error', reject, { once: true });
    });

    const browser = new Session(socket, null);
    const pageUrl = `http://127.0.0.1:${port}/`;

    const target = await browser.send('Target.createTarget', { url: pageUrl });
    const attached = await browser.send('Target.attachToTarget', {
      targetId: target.targetId,
      flatten: true,
    });
    const page = new Session(socket, attached.sessionId);

    const pageLog = [];
    socket.addEventListener('message', (event) => {
      const message = JSON.parse(event.data);
      if (message.sessionId !== attached.sessionId) return;
      if (message.method === 'Runtime.consoleAPICalled') {
        pageLog.push(`console.${message.params.type}: ${message.params.args.map((a) => a.value ?? a.description).join(' ')}`);
      }
      if (message.method === 'Runtime.exceptionThrown') {
        const detail = message.params.exceptionDetails;
        pageLog.push(`exception: ${detail.exception?.description || detail.text}`);
      }
      if (message.method === 'Network.loadingFailed') {
        pageLog.push(`loadingFailed: ${message.params.errorText}`);
      }
    });

    await page.send('Runtime.enable');
    await page.send('Network.enable');

    try {
      await waitFor(async () => (await page.evaluate('typeof window.__receiptPage')) === 'object', 12000);
    } catch (error) {
      const state = await page.evaluate('({ href: location.href, ready: document.readyState, title: document.title })').catch(() => 'unavailable');
      throw new Error(`${error.message}; page=${JSON.stringify(state)}; log=${pageLog.join(' | ') || '(empty)'}`);
    }

    // --- 1. Page wiring and initial DOM -----------------------------------
    const initial = await page.evaluate(`(() => ({
      retainedText: document.querySelector('[data-testid="retained"] .gauge-value')?.textContent,
      hasBatches: !!document.querySelector('#batches'),
      hasLog: !!document.querySelector('#delivery-log'),
      tooManyBodies: document.querySelectorAll('.cell-body').length,
    }))()`);
    check('页面入口可渲染', initial.hasBatches && initial.hasLog, JSON.stringify(initial));
    check('初始保留为 0', initial.retainedText === '0', initial.retainedText);

    // --- 2. Public sample, step by step -----------------------------------
    const sample = await page.evaluate(`(() => {
      const p = window.__receiptPage;
      p.reset();
      const snap = () => p.snapshot();
      const out = [];
      const step = (batch, index, body, note) => {
        const r = p.deliver(batch, index, body);
        const s = snap();
        out.push({
          note, status: r.status, published: r.publishedIndexes,
          retained: s.totals.retainedFullBodies,
          pendingDistinct: s.totals.pendingDistinct,
          aPrefix: s.batches.find(b => b.id === 'A')?.publishedCount ?? 0,
          bPrefix: s.batches.find(b => b.id === 'B')?.publishedCount ?? 0,
        });
      };
      step('A', 2, 'A-2', 'A 先来 2');
      step('A', 2, 'A-2', 'A 重送 2');
      step('A', 0, 'A-0', 'A 补 0');
      step('B', 0, 'B-0', 'B 来 0');
      step('B', 1, 'B-1', 'B 来 1');
      step('A', 1, 'A-1', 'A 补 1');
      return { out, totals: snap().totals, downstream: p.downstreamFingerprint() };
    })()`);

    const s = sample.out;
    check('样例 1：A#2 先到不公布', s[0].status === 'buffered' && s[0].aPrefix === 0, JSON.stringify(s[0]));
    check('样例 2：A#2 重送为 duplicate', s[1].status === 'duplicate', s[1].status);
    check('样例 3：两次 A#2 只占一个待收正文', s[1].retained === 1, s[1].retained);
    check('样例 4：A#0 可显示而 #2 仍等待', s[2].published.join() === '0' && s[2].aPrefix === 1, JSON.stringify(s[2].published));
    check('样例 5：A 缺口期间 B 照常公布', s[3].bPrefix === 1 && s[4].bPrefix === 2, `${s[3].bPrefix}/${s[4].bPrefix}`);
    check('样例 6：A#1 到齐后连发 1,2', s[5].published.join() === '1,2' && s[5].aPrefix === 3, JSON.stringify(s[5].published));
    check('样例 7：公布后页面缓冲清零', s[5].retained === 0, s[5].retained);
    const downstreamSeq = sample.downstream;
    const byBatch = (batch) => downstreamSeq.filter((entry) => entry.startsWith(`${batch}:`));
    check(
      '样例 8：下游按公布顺序持有 5 条，批内严格按号递增',
      downstreamSeq.length === 5 &&
        byBatch('A').join('|') === 'A:0:A-0|A:1:A-1|A:2:A-2' &&
        byBatch('B').join('|') === 'B:0:B-0|B:1:B-1',
      downstreamSeq.join('|'),
    );

    // --- 3. Rendered DOM reflects the prefix -----------------------------
    const dom = await page.evaluate(`(() => {
      const p = window.__receiptPage;
      p.reset();
      p.deliver('A', 0, 'A-0');
      p.deliver('A', 2, 'A-2');
      p.deliver('B', 0, 'B-0');
      const stripA = document.querySelector('[data-testid="prefix-A"]');
      const cell = (index) => stripA?.children[index]?.className || '';
      const gauge = document.querySelector('[data-testid="retained"]');
      return {
        cell0: cell(0),
        cell1: cell(1),
        cell2: cell(2),
        retained: gauge.dataset.retained,
        pending: gauge.dataset.pending,
        stripBChildren: document.querySelector('[data-testid="prefix-B"]')?.children.length,
        logRows: document.querySelectorAll('[data-testid="log-row"]').length,
      };
    })()`);
    check('DOM：已公布单元标记 published', dom.cell0.includes('published'), dom.cell0);
    check('DOM：缺口单元标记 gap', dom.cell1.includes('gap'), dom.cell1);
    check('DOM：等待中的 #2 显示正文', dom.cell2.includes('waiting'), dom.cell2);
    check('DOM：保留计数 = 缺口消息数', dom.retained === '1' && dom.pending === '1', `${dom.retained}/${dom.pending}`);
    check('DOM：B 批照常显示', dom.stripBChildren >= 1, dom.stripBChildren);
    check('DOM：回执行存在', dom.logRows === 3, dom.logRows);

    // --- 4. Replay storm: retained count bounded by distinct gapped numbers
    const storm = await page.evaluate(`(() => {
      const p = window.__receiptPage;
      p.reset();
      let exceeded = false;
      for (let round = 0; round < 40; round += 1) {
        p.deliver('A', 5, 'A-5');
        p.deliver('B', 3, 'B-3');
        p.deliver('A', 5, 'A-5');
        const t = p.totals();
        if (t.retainedFullBodies > t.pendingDistinct) exceeded = true;
      }
      p.deliver('A', 0, 'A-0');
      p.deliver('B', 0, 'B-0');
      p.deliver('A', 1, 'A-1');
      const totals = p.totals();
      return {
        exceeded,
        retained: totals.retainedFullBodies,
        peak: totals.peakRetained,
        duplicates: totals.duplicates,
        downstream: p.downstreamCount(),
        maxCells: document.querySelectorAll('.cell-body').length,
      };
    })()`);
    check('风暴：重复从不使保留增加', !storm.exceeded, JSON.stringify(storm));
    check('风暴：峰值不超过不同缺口消息数', storm.peak <= 2, storm.peak);
    check('风暴：重送均为 duplicate', storm.duplicates >= 118, storm.duplicates);
    check('风暴：下游只收已确认的 3 条（A0/B0/A1）', storm.downstream === 3, storm.downstream);
    check('风暴：页面正文单元不随重复增长', storm.maxCells <= 6, storm.maxCells);

    // --- 5. Same number, different body ----------------------------------
    const mismatch = await page.evaluate(`(() => {
      const p = window.__receiptPage;
      p.reset();
      p.deliver('A', 0, 'A-0');
      const badPublished = p.deliver('A', 0, 'A-0-changed');
      p.deliver('A', 2, 'A-2');
      const badBuffered = p.deliver('A', 2, 'A-2-changed');
      p.deliver('A', 1, 'A-1');
      return {
        badPublished: badPublished.status,
        badBuffered: badBuffered.status,
        downstream: p.downstreamFingerprint(),
        violations: p.totals().violations,
      };
    })()`);
    check('同号异文（已公布）被拒', mismatch.badPublished === 'rejected:body-mismatch', mismatch.badPublished);
    check('同号异文（缓冲）被拒', mismatch.badBuffered === 'rejected:body-mismatch', mismatch.badBuffered);
    check(
      '拒绝后下游正文仍为原值',
      mismatch.downstream.join('|') === 'A:0:A-0|A:1:A-1|A:2:A-2',
      mismatch.downstream.join('|'),
    );
    check('同号异文计数 = 2', mismatch.violations === 2, mismatch.violations);

    // --- 5b. Control panel stays in sync after deliveries ----------------
    const controls = await page.evaluate(`(() => {
      const p = window.__receiptPage;
      p.reset();
      p.deliver('A', 0, 'A-0');
      p.deliver('B', 0, 'B-0');
      const titles = [...document.querySelectorAll('.batch-control-title')].map((n) => n.textContent);
      const sendA = [...document.querySelectorAll('.batch-control')][0]
        ?.querySelectorAll('button')[0]?.textContent;
      return { titles, sendA };
    })()`);
    check(
      '批控制栏随投递刷新“下一可送编号”',
      controls.titles[0].includes('下一可送编号 1') && controls.titles[1].includes('下一可送编号 1'),
      controls.titles.join(' / '),
    );
    check('批控制栏按钮标签同步', controls.sendA === '送 #1', controls.sendA);

    // --- 6. Invalid input, manual form path ------------------------------
    const invalid = await page.evaluate(`(() => {
      const p = window.__receiptPage;
      p.reset();
      const statuses = [
        p.deliver('', 0, 'x').status,
        p.deliver('A', -1, 'x').status,
        p.deliver('A', 1.5, 'x').status,
        p.deliver('A', 0, '').status,
      ];
      const before = p.totals().rejectedInvalid;
      document.querySelector('#manual-batch').value = 'A';
      document.querySelector('#manual-index').value = 'abc';
      document.querySelector('#manual-body').value = '正文';
      document.querySelector('#manual-form').dispatchEvent(new Event('submit', { cancelable: true }));
      const after = p.totals().rejectedInvalid;
      const hint = document.querySelector('#manual-hint').textContent;
      return { statuses, before, after, hint, batches: p.snapshot().batches.length };
    })()`);
    check('非法字段全部被拒', invalid.statuses.every((x) => x === 'rejected:invalid'), invalid.statuses.join(','));
    check('非法输入不建批', invalid.batches === 0, invalid.batches);
    check('手动表单非法编号被计数并提示', invalid.after === invalid.before + 1 && /被拒绝/.test(invalid.hint), invalid.hint);

    // --- 7. Two batches independence under a deep gap ---------------------
    const independence = await page.evaluate(`(() => {
      const p = window.__receiptPage;
      p.reset();
      p.deliver('A', 300, 'A-300');
      for (let i = 0; i < 12; i += 1) p.deliver('B', i, 'B-' + i);
      const snap = p.snapshot();
      const a = snap.batches.find((b) => b.id === 'A');
      const b = snap.batches.find((b) => b.id === 'B');
      return { aPrefix: a.publishedCount, bPrefix: b.publishedCount, retained: snap.totals.retainedFullBodies };
    })()`);
    check('A 的深缺口不阻断 B', independence.aPrefix === 0 && independence.bPrefix === 12, JSON.stringify(independence));
    check('深缺口仅保留 1 条正文', independence.retained === 1, independence.retained);

    // --- 8. Preset "运行公开样例" button plays the real scripted flow -----
    await page.evaluate(`(() => {
      const p = window.__receiptPage;
      p.reset();
      const speed = document.querySelector('#speed');
      speed.value = '60';
      speed.dispatchEvent(new Event('input'));
      document.querySelector('#run-sample').click();
    })()`);

    await waitFor(async () => {
      const state = await page.evaluate(`(() => {
        const p = window.__receiptPage;
        const s = p.snapshot();
        const a = s.batches.find((b) => b.id === 'A');
        const b = s.batches.find((b) => b.id === 'B');
        return {
          rows: document.querySelectorAll('[data-testid="log-row"]').length,
          aPrefix: a?.publishedCount ?? 0,
          bPrefix: b?.publishedCount ?? 0,
          retained: s.totals.retainedFullBodies,
        };
      })()`);
      return state.rows === 6 && state.aPrefix === 3 && state.bPrefix === 2 && state.retained === 0;
    }, 12000, 200);

    const played = await page.evaluate(`(() => {
      const s = window.__receiptPage.snapshot();
      return {
        aPrefix: s.batches.find((b) => b.id === 'A')?.publishedCount,
        bPrefix: s.batches.find((b) => b.id === 'B')?.publishedCount,
        retained: s.totals.retainedFullBodies,
        duplicates: s.totals.duplicates,
        downstream: window.__receiptPage.downstreamCount(),
      };
    })()`);
    check('样例按钮播放完毕：A 前缀 0…2', played.aPrefix === 3, played.aPrefix);
    check('样例按钮播放完毕：B 前缀 0…1', played.bPrefix === 2, played.bPrefix);
    check('样例按钮播放完毕：缓冲清空', played.retained === 0, played.retained);
    check('样例按钮播放完毕：一次重复、下游 5 条', played.duplicates === 1 && played.downstream === 5, `${played.duplicates}/${played.downstream}`);
  } finally {
    await cleanup();
  }

  let failed = 0;
  for (const result of checks) {
    if (!result.ok) failed += 1;
    console.log(`${result.ok ? 'PASS' : 'FAIL'}  ${result.name}${result.detail ? `  [${result.detail}]` : ''}`);
  }
  console.log(`\n${checks.length - failed}/${checks.length} browser checks passed`);
  if (failed) process.exitCode = 1;
}

main().catch((error) => {
  console.error('browser test crashed:', error);
  process.exitCode = 1;
});
