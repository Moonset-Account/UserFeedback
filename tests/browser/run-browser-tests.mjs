// 真实浏览器端到端测试（零依赖，仅用 Node 内置 WebSocket 驱动本机 Chrome CDP）。
// 不联网、不装包；全部资源来自 127.0.0.1 本地静态服务。
// 核验：只读席 4KiB/暂停/首句、制作席双修订只显示最新、组合字符等价命中、
// 8192 词冷负载下主线程无 ≥50ms 长任务、整会话脚本 ≤68KiB。
import { spawn } from 'node:child_process';
import { mkdtemp, rm, existsSync } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import assert from 'node:assert/strict';
import { createApp } from '../../server.mjs';

const CHROME_CANDIDATES = [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser'
];
const LONG_TASK_MS = 50;
const SCRIPT_BUDGET_VIEWER = 4096;
const SCRIPT_BUDGET_TOTAL = 69632; // 68 KiB

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];
const check = (name, fn) => results.push({ name, fn });

class CDP {
  constructor(wsURL) {
    this.ws = new WebSocket(wsURL);
    this.nextId = 1;
    this.pending = new Map();
    this.events = [];
    this.waiters = new Map();
    this.ready = new Promise((resolve, reject) => {
      this.ws.addEventListener('open', () => resolve(), { once: true });
      this.ws.addEventListener('error', () => reject(new Error('CDP WebSocket 连接失败')), { once: true });
    });
    this.ws.addEventListener('message', (ev) => this.onMessage(JSON.parse(ev.data)));
  }
  onMessage(msg) {
    if (msg.id && this.pending.has(msg.id)) {
      const { resolve, reject } = this.pending.get(msg.id);
      this.pending.delete(msg.id);
      msg.error ? reject(new Error(JSON.stringify(msg.error))) : resolve(msg.result);
      return;
    }
    if (!msg.method) return;
    this.events.push(msg);
    for (const w of this.waiters.get(msg.method) || []) {
      if (w.predicate(msg)) {
        clearTimeout(w.timer);
        w.resolve(msg.params);
      }
    }
  }
  // 单连接：会话命令通过 params.sessionId 透传（CDP 扁平会话模式）
  send(method, params = {}) {
    const id = this.nextId++;
    this.ws.send(JSON.stringify({ id, method, params }));
    return new Promise((resolve, reject) => this.pending.set(id, { resolve, reject }));
  }
  waitEvent(method, predicate = () => true, timeoutMs = 10000) {
    const hit = this.events.find((e) => e.method === method && predicate(e));
    if (hit) return Promise.resolve(hit.params);
    return new Promise((resolve, reject) => {
      const list = this.waiters.get(method) || [];
      const entry = { predicate, resolve };
      entry.timer = setTimeout(() => {
        const i = list.indexOf(entry);
        if (i >= 0) list.splice(i, 1);
        reject(new Error(`等待 CDP 事件 ${method} 超时`));
      }, timeoutMs);
      list.push(entry);
      this.waiters.set(method, list);
    });
  }
}

class Page {
  constructor(cdp, sessionId, targetId) {
    this.cdp = cdp;
    this.sessionId = sessionId;
    this.targetId = targetId;
  }
  send(method, params = {}) {
    return this.cdp.send(method, { ...params, sessionId: this.sessionId });
  }
  waitEvent(method, predicate = () => true, timeoutMs = 10000) {
    const sessionPredicate = (e) => e.sessionId === this.sessionId && predicate(e);
    return this.cdp.waitEvent(method, sessionPredicate, timeoutMs);
  }
  async eval(expression, awaitPromise = true) {
    const r = await this.send('Runtime.evaluate', { expression, awaitPromise, returnByValue: true });
    if (r.exceptionDetails) {
      throw new Error('页面异常: ' + (r.exceptionDetails.exception?.description || r.exceptionDetails.text));
    }
    return r.result.value;
  }
  async close() {
    await this.cdp.send('Target.closeTarget', { targetId: this.targetId }).catch(() => {});
  }
}

async function launchChrome() {
  const chrome = CHROME_CANDIDATES.find((p) => existsSync(p));
  if (!chrome) throw new Error('未找到本机 Chrome/Chromium');
  const profile = await mkdtemp(join(tmpdir(), 'cdp-profile-'));
  const proc = spawn(chrome, [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--user-data-dir=' + profile,
    '--remote-debugging-port=0',
    '--remote-allow-origins=*',
    'about:blank'
  ], { stdio: ['ignore', 'pipe', 'pipe'] });

  let stderr = '';
  proc.stderr.on('data', (d) => { stderr += d.toString(); });
  const deadline = Date.now() + 15000;
  let wsURL = '';
  while (Date.now() < deadline) {
    const m = stderr.match(/DevTools listening on (ws:\/\/[^\s]+)/);
    if (m) { wsURL = m[1]; break; }
    await sleep(100);
  }
  if (!wsURL) throw new Error('Chrome 未输出 DevTools 端口');

  const cdp = new CDP(wsURL);
  await cdp.ready;
  await cdp.send('Target.setDiscoverTargets', { discover: true });

  return {
    cdp,
    async newPage(url) {
      const { targetId } = await cdp.send('Target.createTarget', { url });
      const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true });
      const page = new Page(cdp, sessionId, targetId);
      await page.send('Page.enable');
      await page.send('Runtime.enable');
      await page.send('Network.enable');
      await page.waitEvent('Page.frameNavigated', (e) => e.params.frame.url === url, 10000);
      return page;
    },
    async dispose() {
      cdp.ws.close();
      proc.kill('SIGTERM');
      await rm(profile, { recursive: true, force: true });
    }
  };
}

function collectScripts(cdp, sessionId, base) {
  const map = new Map();
  for (const e of cdp.events) {
    if (e.method !== 'Network.responseReceived' || e.sessionId !== sessionId) continue;
    const { url, mimeType, headers } = e.params.response;
    if (!url.startsWith(base)) continue;
    if (mimeType.includes('javascript') || url.endsWith('.mjs') || url.endsWith('.js')) {
      map.set(url, Number(headers['content-length'] || 0));
    }
  }
  return [...map.entries()].map(([url, bytes]) => ({ url: url.replace(base, ''), bytes }));
}

const waitProofApi = `
  new Promise((resolve) => {
    const t = setInterval(() => {
      if (window.subtitleProof) { clearInterval(t); resolve(true); }
    }, 10);
  })
`;

// ---------- 测试 1：只读观众冷开 ----------
check('只读席：冷开首句立即可见、暂停即时响应、脚本正文 ≤4 KiB 且无校对代码', async (harness, base) => {
  const page = await harness.newPage(base + '/');
  await page.eval(`window.subtitleApp.ready`);
  await sleep(200);

  const text = await page.eval(`window.subtitleApp.currentText()`);
  assert.match(text, /词7937é/, '首句应显示本轨首句（预组 é）');
  assert.equal(await page.eval(`window.subtitleApp.isPaused()`), false);

  const t0 = await page.eval(`performance.now()`);
  await page.eval(`window.subtitleApp.togglePause()`);
  const t1 = await page.eval(`performance.now()`);
  assert.equal(await page.eval(`window.subtitleApp.isPaused()`), true);
  assert.ok(t1 - t0 < 50, `暂停响应耗时 ${t1 - t0}ms 异常`);

  const scripts = collectScripts(harness.cdp, page.sessionId, base);
  const total = scripts.reduce((s, x) => s + x.bytes, 0);
  assert.ok(scripts.length >= 1, '应至少加载播放器脚本');
  assert.ok(total <= SCRIPT_BUDGET_VIEWER, `只读脚本合计 ${total}B > 4096B: ${JSON.stringify(scripts)}`);
  assert.ok(scripts.every((s) => !s.url.includes('proof')), '只读席不得拉取校对脚本');
  assert.equal(await page.eval(`'subtitleProof' in window`), false, '只读席不得挂载校对 API');

  const errors = harness.cdp.events.filter(
    (e) => e.method === 'Runtime.exceptionThrown' && e.sessionId === page.sessionId
  );
  assert.equal(errors.length, 0, '只读页面存在 JS 异常');
  await page.close();
  return { scripts, total };
});

// ---------- 测试 2：制作席冷负载、双修订、长任务 ----------
check('制作席：8192词冷负载展开无≥50ms长任务，双修订只显示最新，组合字符等价命中', async (harness, base) => {
  const page = await harness.newPage(base + '/?mode=studio');
  await page.eval(`window.subtitleApp.ready`);
  await sleep(200);

  await page.eval(`
    window.__longTasks = [];
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) window.__longTasks.push(Math.round(e.duration * 100) / 100);
    }).observe({ entryTypes: ['longtask'] });
    true
  `);

  await page.eval(`document.getElementById('openProofBtn').click()`);
  await page.eval(waitProofApi);
  await sleep(300); // 让展开阶段任务充分计入长任务观测窗口

  // 同帧连续推送两次修订（题面：同时收到两次修订）
  const seqs = await page.eval(`
    (() => {
      const a = window.subtitleProof.sendRevision(0, 'nfc');    // 预组 é
      const b = window.subtitleProof.sendRevision(337, 'nfd');  // e+组合重音，更新
      return [a, b];
    })()
  `);
  assert.deepEqual(seqs, [1, 2]);
  await page.eval(`window.subtitleProof.whenIdle()`);
  await sleep(500); // 分批渲染完成，闭合长任务观测窗口

  const state = await page.eval(`window.subtitleProof.getState()`);
  assert.equal(state.renderedSeq, 2, '只应渲染最新修订 seq=2');
  assert.equal(state.renderedCount, 2048, '应显示最新 2048 个编号');
  assert.equal(state.dropped, 1, '中间修订应被丢弃一次');

  const items = await page.eval(
    `Array.from(document.querySelectorAll('#proofList li')).slice(0, 3).map((n) => n.textContent)`
  );
  const ids = items.map((s) => Number(/词条 #(\d+)/.exec(s)[1]));
  const expected = [0, 1, 2].map((j) => (7937 + j * 17 + 337) % 8192);
  assert.deepEqual(ids, expected, '命中编号须与索引公式一致（组合字符形态）');

  const observed = await page.eval(`window.__longTasks`);
  const bad = observed.filter((d) => d >= LONG_TASK_MS);
  assert.equal(bad.length, 0, `主线程出现 ≥50ms 长任务: ${JSON.stringify(bad)}`);

  const openMeasure = await page.eval(
    `performance.getEntriesByName('proof:open-to-mount').map((e) => Math.round(e.duration * 100) / 100)`
  );
  assert.equal(openMeasure.length, 1);

  const scripts = collectScripts(harness.cdp, page.sessionId, base);
  const total = scripts.reduce((s, x) => s + x.bytes, 0);
  assert.ok(total <= SCRIPT_BUDGET_TOTAL, `整会话脚本 ${total}B > 68KiB`);
  assert.ok(scripts.some((s) => s.url.includes('proof-worker')), '校对应经 worker 离主线程执行');
  await page.close();
  return { scripts, total, longTasksObserved: observed, openToMountMs: openMeasure[0] };
});

// ---------- 测试 3：边界偏移 237（命中 8191 并回绕） ----------
check('边界条件：偏移237一轮命中 8191 并正确回绕', async (harness, base) => {
  const page = await harness.newPage(base + '/?mode=studio');
  await page.eval(`window.subtitleApp.ready`);
  await page.eval(`document.getElementById('openProofBtn').click()`);
  await page.eval(waitProofApi);
  await page.eval(`window.subtitleProof.sendRevision(237, 'nfc')`);
  await page.eval(`window.subtitleProof.whenIdle()`);
  await sleep(300);
  const state = await page.eval(`window.subtitleProof.getState()`);
  assert.equal(state.renderedCount, 2048);
  const around = await page.eval(
    `Array.from(document.querySelectorAll('#proofList li')).slice(0, 3).map((n) => Number(/词条 #(\\d+)/.exec(n)[1]))`
  );
  assert.deepEqual(around, [(7937 + 237) % 8192, 8191, 16], '边界 8191 与回绕 16 必须正确');
  await page.close();
  return { around };
});

// ---------- 测试 4：HTTP 层独立核验响应字节与 MIME ----------
check('HTTP 核验：Content-Length 与实际字节一致，.mjs 以 JS MIME 提供且 no-store', async (_harness, base) => {
  for (const path of ['/src/player.mjs', '/src/proof-core.mjs', '/src/proof-panel.mjs', '/src/proof-worker.mjs']) {
    const res = await fetch(base + path, { headers: { 'Accept-Encoding': 'identity' } });
    assert.ok(res.headers.get('content-type').includes('javascript'), path + ' MIME 错误');
    assert.equal(res.headers.get('cache-control'), 'no-store');
    const buf = new Uint8Array(await res.arrayBuffer());
    assert.equal(buf.length, Number(res.headers.get('content-length')), path + ' 字节不一致');
  }
  const missing = await fetch(base + '/src/nonexistent.mjs');
  assert.equal(missing.status, 404);
  return { checked: 4 };
});

async function main() {
  // 同进程挂载静态应用到 127.0.0.1 随机端口（不派生服务进程，仅 Chrome 为外部进程）
  const app = createApp();
  await new Promise((resolve) => app.listen(0, '127.0.0.1', resolve));
  const port = app.address().port;
  const base = `http://127.0.0.1:${port}`;
  const trackRes = await fetch(base + '/track.json');
  if (!trackRes.ok) throw new Error('track.json 不可用');
  const harness = await launchChrome();
  let failed = 0;
  const summary = [];
  try {
    for (const { name, fn } of results) {
      const t0 = performance.now();
      try {
        const detail = await fn(harness, base);
        const ms = Math.round(performance.now() - t0);
        summary.push({ name, ok: true, ms, detail });
        console.log(`  ✔ ${name} (${ms}ms)`);
      } catch (err) {
        failed++;
        summary.push({ name, ok: false, error: err.message });
        console.log(`  ✖ ${name}\n      ${err.message}`);
      }
    }
  } finally {
    await harness.dispose();
    app.close();
  }
  console.log('\n---- 明细 ----');
  for (const s of summary) {
    if (s.ok) console.log(`· ${s.name}:`, JSON.stringify(s.detail));
  }
  if (failed) {
    console.log(`\n${failed} 项浏览器测试失败`);
    process.exit(1);
  }
  console.log(`\n全部 ${summary.length} 项浏览器测试通过`);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
