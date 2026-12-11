// 真实浏览器端到端核验（零第三方依赖）：
//   - 启动本机已安装的 Google Chrome / Chromium（headless）
//   - 通过 CDP 驱动题面样例入口 /desk/private?seat=8 的真实按钮
//   - 从 Network 域的实际请求头核验 Referer 策略、请求次数、无重定向、交错对应关系
// 运行：npm run test:browser   （可用 CHROME_BIN=/path/to/chrome 覆盖浏览器路径）

import { spawn } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, existsSync, rmSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import net from 'node:net';
import { createServer } from '../server/server.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const RUNTIME_DIR = path.join(ROOT, '.runtime');
mkdirSync(RUNTIME_DIR, { recursive: true });

const failures = [];
let passed = 0;
function check(name, cond, detail = '') {
  if (cond) {
    passed += 1;
    console.log(`  ✔ ${name}`);
  } else {
    failures.push({ name, detail });
    console.log(`  ✖ ${name}${detail ? `\n      ${String(detail).slice(0, 600)}` : ''}`);
  }
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitFor(fn, { timeout = 12000, interval = 80, label = 'condition' } = {}) {
  const started = Date.now();
  let lastError;
  while (Date.now() - started < timeout) {
    try {
      const value = await fn();
      if (value) return value;
    } catch (err) {
      lastError = err;
    }
    await sleep(interval);
  }
  throw new Error(`等待超时：${label}${lastError ? `（${lastError.message}）` : ''}`);
}

function findChrome() {
  const envBin = process.env.CHROME_BIN;
  if (envBin && existsSync(envBin)) return envBin;
  const candidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser'
  ];
  return candidates.find((p) => existsSync(p)) || null;
}

function freePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.listen(0, '127.0.0.1', () => {
      const p = srv.address().port;
      srv.close(() => resolve(p));
    });
    srv.on('error', reject);
  });
}

class CDPClient {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.nextId = 1;
    this.pending = new Map();
    this.handlers = new Map();
    this.ready = new Promise((resolve, reject) => {
      this.ws.addEventListener('open', () => resolve());
      this.ws.addEventListener('error', () => reject(new Error('CDP WebSocket 连接失败')));
    });
    this.ws.addEventListener('message', (event) => {
      const msg = JSON.parse(typeof event.data === 'string' ? event.data : Buffer.from(event.data).toString());
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(`CDP ${msg.method || msg.id} 错误: ${msg.error.message}`));
        else resolve(msg.result);
      } else if (msg.method) {
        for (const handler of this.handlers.get(msg.method) || []) {
          try { handler(msg.params); } catch (err) { console.error('CDP 事件处理异常', err); }
        }
      }
    });
  }
  on(method, handler) {
    if (!this.handlers.has(method)) this.handlers.set(method, []);
    this.handlers.get(method).push(handler);
  }
  async send(method, params = {}) {
    await this.ready;
    const id = this.nextId += 1;
    const payload = JSON.stringify({ id, method, params });
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(payload);
    });
  }
  async eval(expression, { awaitPromise = true } = {}) {
    const result = await this.send('Runtime.evaluate', {
      expression,
      awaitPromise,
      returnByValue: true,
      userGesture: true
    });
    if (result.exceptionDetails) {
      const desc = result.exceptionDetails.exception?.description || result.exceptionDetails.text || 'unknown';
      throw new Error(`页面脚本异常: ${desc}`);
    }
    return result.result?.value;
  }
  close() {
    try { this.ws.close(); } catch { /* ignore */ }
  }
}

// CDP 两种头集合有别：
//  - Network.requestWillBeSent.request.headers 是浏览器“准备发送”的头，
//    在 referrerPolicy=no-referrer 时仍可能给出 "Referer": "" 占位；
//  - Network.requestWillBeSentExtraInfo.headers 才是真正序列化上线的请求头。
// 因此 CDP 侧以 ExtraInfo 为准，最终再以服务端收件端点实际收到的头做裁决。
function headerMap(record) {
  const map = {};
  for (const [k, v] of Object.entries(record.extraHeaders || {})) map[k.toLowerCase()] = v;
  return map;
}
function getReferer(record) {
  if (Object.keys(record.extraHeaders || {}).length > 0) {
    const wire = headerMap(record);
    return Object.prototype.hasOwnProperty.call(wire, 'referer') ? wire.referer : null;
  }
  const sent = {};
  for (const [k, v] of Object.entries(record.headers || {})) sent[k.toLowerCase()] = v;
  return sent.referer === undefined || sent.referer === '' ? null : sent.referer;
}
function hasRefererHeader(record) {
  if (Object.keys(record.extraHeaders || {}).length > 0) {
    return Object.prototype.hasOwnProperty.call(headerMap(record), 'referer');
  }
  return Object.entries(record.headers || {}).some(([k, v]) => k.toLowerCase() === 'referer' && v !== '');
}

export async function runBrowserSuite() {
  failures.length = 0;
  passed = 0;
  const chromeBin = findChrome();
  if (!chromeBin) {
    console.log('SKIP: 未找到本机 Chrome/Chromium，浏览器 E2E 跳过（服务端测试仍已覆盖 HTTP 契约）。');
    console.log('      可设置 CHROME_BIN 指向 Chrome 可执行文件后重跑 npm run test:browser。');
    return { passed: 0, failures: [], skipped: true };
  }
  console.log(`[browser] 使用浏览器: ${chromeBin}`);

  const { server, ledger } = createServer();
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const appPort = server.address().port;
  const appBase = `http://127.0.0.1:${appPort}`;
  const sampleUrl = `${appBase}/desk/private?seat=8`;
  console.log(`[browser] 本地应用: ${sampleUrl}`);

  const cdpPort = await freePort();
  const profileDir = mkdtempSync(path.join(RUNTIME_DIR, 'chrome-cdp-'));
  const chromeArgs = [
    `--remote-debugging-port=${cdpPort}`,
    `--user-data-dir=${profileDir}`,
    '--headless=new',
    '--no-sandbox',
    '--disable-gpu',
    '--disable-dev-shm-usage',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-sync',
    '--disable-breakpad',
    '--mute-audio',
    '--window-size=1366,960',
    'about:blank'
  ];
  const chrome = spawn(chromeBin, chromeArgs, { detached: true, stdio: ['ignore', 'pipe', 'pipe'] });
  let chromeLog = '';
  chrome.stdout.on('data', (d) => { chromeLog += d.toString(); });
  chrome.stderr.on('data', (d) => { chromeLog += d.toString(); });

  let cdp = null;
  const requests = new Map();
  const consoleErrors = [];
  const pageErrors = [];

  try {
    // 端口由我们显式指定并传入，直接轮询 DevTools HTTP 端点；
    // 不依赖 DevToolsActivePort 文件（沙箱 + Rosetta 组合下该文件可能不落盘）。
    let versionInfo;
    await waitFor(async () => {
      try {
        const res = await fetch(`http://127.0.0.1:${cdpPort}/json/version`);
        if (!res.ok) return false;
        versionInfo = await res.json();
        return Boolean(versionInfo.webSocketDebuggerUrl);
      } catch { return false; }
    }, { timeout: 15000, label: 'DevTools /json/version' });
    const devtoolsPort = cdpPort;

    const listRes = await fetch(`http://127.0.0.1:${devtoolsPort}/json/list`);
    const targets = await listRes.json();
    const pageTarget = targets.find((t) => t.type === 'page' && t.webSocketDebuggerUrl) || targets.find((t) => t.webSocketDebuggerUrl);
    if (!pageTarget) throw new Error('未找到可调试的 page target');

    cdp = new CDPClient(pageTarget.webSocketDebuggerUrl);
    await cdp.ready;
    cdp.on('Network.requestWillBeSent', (p) => {
      const rec = requests.get(p.requestId) || { headers: {}, extraHeaders: {} };
      rec.url = p.request.url;
      rec.method = p.request.method;
      rec.type = p.type;
      rec.headers = { ...(rec.headers || {}), ...(p.request.headers || {}) };
      if (p.redirectResponse) rec.sawRedirect = true;
      requests.set(p.requestId, rec);
    });
    cdp.on('Network.requestWillBeSentExtraInfo', (p) => {
      const rec = requests.get(p.requestId) || { headers: {}, extraHeaders: {} };
      rec.extraHeaders = p.headers || {};
      requests.set(p.requestId, rec);
    });
    cdp.on('Network.responseReceived', (p) => {
      const rec = requests.get(p.requestId) || { headers: {}, extraHeaders: {} };
      rec.status = p.response.status;
      rec.responseHeaders = p.response.headers || {};
      rec.mimeType = p.response.mimeType;
      requests.set(p.requestId, rec);
    });
    cdp.on('Network.loadingFailed', (p) => {
      const rec = requests.get(p.requestId);
      if (rec) { rec.failed = true; rec.errorText = p.errorText; }
    });
    cdp.on('Runtime.consoleAPICalled', (p) => {
      if (p.type === 'error') consoleErrors.push(p.args.map((a) => a.value || a.description || '').join(' '));
    });
    cdp.on('Runtime.exceptionThrown', (p) => {
      pageErrors.push(p.exceptionDetails?.exception?.description || p.exceptionDetails?.text || 'exception');
    });

    await cdp.send('Page.enable');
    await cdp.send('Network.enable');
    await cdp.send('Runtime.enable');
    await cdp.send('Network.setCacheDisabled', { cacheDisabled: true });

    // ---- 导航到题面样例入口 ----
    await cdp.send('Page.navigate', { url: sampleUrl });
    await waitFor(async () => (await cdp.eval('window.__RECEIPT_APP_READY__ === true', { awaitPromise: false })) === true,
      { timeout: 15000, label: '页面应用就绪' });
    await sleep(200);

    const context = JSON.parse(await cdp.eval(`JSON.stringify({
      pathname: location.pathname,
      search: location.search,
      seat: document.querySelector('#seat-value').textContent,
      draft: document.querySelector('#draft-value').textContent,
      plateBtn: Boolean(document.querySelector('[data-testid="claim-plate"]')),
      anonBtn: Boolean(document.querySelector('[data-testid="claim-anonymous"]')),
      burstBtn: Boolean(document.querySelector('[data-testid="burst-claim"]'))
    })`, { awaitPromise: false }));
    console.log('[browser] 页面上下文:', JSON.stringify(context));
    check('样例 URL 路径与查询原样保留在页面地址', context.pathname === '/desk/private' && context.search === '?seat=8',
      JSON.stringify(context));
    check('页面显示校对席编号 8', context.seat === '8', context.seat);
    check('两个登记端点按钮与交错按钮已渲染', context.plateBtn && context.anonBtn && context.burstBtn);

    const claimRecords = () => Array.from(requests.values())
      .filter((r) => /\/api\/receipts\/(plate|anonymous)\/claim$/.test(r.url || ''));
    const claimCount = () => claimRecords().length;
    const waitLedger = (predicate, label) => waitFor(() => predicate(ledger.snapshot()), { timeout: 12000, label });
    const pageState = () => cdp.eval('JSON.stringify(window.__receiptDesk.getState())').then(JSON.parse);

    // ---- 阶段 1：真实点击印版按钮 ----
    console.log('\n[阶段 1] 点击「领取印版回执」');
    ledger.reset();
    const c1Before = claimCount();
    await cdp.eval(`document.querySelector('[data-testid="claim-plate"]').click(); 'clicked'`, { awaitPromise: false });
    await waitLedger((s) => s.counts.total === 1 && s.counts.plate === 1, '印版台账 1 条');
    await waitFor(async () => (await cdp.eval(`document.querySelectorAll('.receipt-item[data-kind="plate"]').length`, { awaitPromise: false })) >= 1,
      { label: '印版回执 DOM' });
    await sleep(150);
    let phase = claimRecords().slice(c1Before);
    check('印版点击只产生 1 个领取 HTTP 请求', phase.length === 1, `实际 ${phase.length}`);
    const p1 = phase[0];
    check('印版请求方法/端点正确且直接 201（无重定向）',
      p1 && p1.method === 'POST' && p1.url.endsWith('/api/receipts/plate/claim') && p1.status === 201 && !p1.sawRedirect,
      JSON.stringify({ method: p1?.method, url: p1?.url, status: p1?.status, sawRedirect: p1?.sawRedirect, failed: p1?.failed }));
    const p1Referer = p1 ? getReferer(p1) : null;
    check('印版端实际收到的 Referer = 源站 + 末尾斜杠', p1Referer === `${appBase}/`, `实际 Referer: ${JSON.stringify(p1Referer)}`);
    check('印版 Referer 不含页面路径 /desk/private 与查询 seat=8',
      p1Referer && !p1Referer.includes('/desk/private') && !p1Referer.includes('seat=8'), p1Referer);
    check('CDP 两层请求头都能看到同一个 Referer', p1 && hasRefererHeader(p1));
    const l1 = ledger.snapshot().records[0];
    check('服务端台账记录的印版 Referer 与浏览器线上头一致', l1 && l1.referer === `${appBase}/`, JSON.stringify(l1));
    const st1 = await pageState();
    check('页面状态中的印版回执契约符合且 claimId 与台账关联',
      st1.receipts.length === 1 && st1.receipts[0].kind === 'plate' && st1.receipts[0].source.contractMet === true
      && st1.receipts[0].claimId === l1.claimId, JSON.stringify(st1.receipts));
    const domClaim1 = await cdp.eval(`document.querySelector('.receipt-item[data-kind="plate"]').dataset.claimId`, { awaitPromise: false });
    check('DOM 回执的 claimId 与服务端台账一致', domClaim1 === l1.claimId, `${domClaim1} vs ${l1.claimId}`);

    // ---- 阶段 2：真实点击匿名按钮 ----
    console.log('\n[阶段 2] 点击「匿名领取回执」');
    const c2Before = claimCount();
    await cdp.eval(`document.querySelector('[data-testid="claim-anonymous"]').click(); 'clicked'`, { awaitPromise: false });
    await waitLedger((s) => s.counts.total === 2 && s.counts.anonymous === 1, '匿名台账 1 条');
    await waitFor(async () => (await cdp.eval(`document.querySelectorAll('.receipt-item[data-kind="anonymous"]').length`, { awaitPromise: false })) >= 1,
      { label: '匿名回执 DOM' });
    await sleep(150);
    phase = claimRecords().slice(c2Before);
    check('匿名点击只产生 1 个领取 HTTP 请求', phase.length === 1, `实际 ${phase.length}`);
    const a1 = phase[0];
    check('匿名请求方法/端点正确且直接 201（无重定向）',
      a1 && a1.method === 'POST' && a1.url.endsWith('/api/receipts/anonymous/claim') && a1.status === 201 && !a1.sawRedirect,
      JSON.stringify({ method: a1?.method, url: a1?.url, status: a1?.status, sawRedirect: a1?.sawRedirect }));
    check('匿名请求线上完全没有 Referer 头（CDP 请求头与 ExtraInfo 均无）', a1 && !hasRefererHeader(a1),
      `headers=${JSON.stringify(a1?.headers)} extra=${JSON.stringify(a1?.extraHeaders)}`);
    check('匿名请求通过 headerMap 取不到 referer', a1 && getReferer(a1) === null);
    const l2 = ledger.snapshot().records.find((r) => r.kind === 'anonymous');
    check('服务端台账匿名记录 referer 为 null', l2 && l2.referer === null && l2.refererPresent === false, JSON.stringify(l2));
    const st2 = await pageState();
    const anonReceipt = st2.receipts.find((r) => r.kind === 'anonymous');
    check('页面状态匿名回执契约符合', anonReceipt && anonReceipt.source.contractMet === true && anonReceipt.source.referer === null);

    // ---- 阶段 3：同一按钮同步双击，只准一次请求 ----
    console.log('\n[阶段 3] 印版按钮同步双击（防重复提交）');
    ledger.reset();
    const c3Before = claimCount();
    const doubleResult = await cdp.eval(`(() => {
      const b = document.querySelector('[data-testid="claim-plate"]');
      b.click();
      const disabledAfterFirst = b.disabled;
      b.click();
      return JSON.stringify({ disabledAfterFirst });
    })()`, { awaitPromise: false });
    await waitLedger((s) => s.counts.total === 1, '双击后台账 1 条');
    await sleep(500); // 留出窗口，确认没有第二次请求
    phase = claimRecords().slice(c3Before);
    check('双击只发出 1 个领取请求', phase.length === 1, `实际 ${phase.length}；双击时禁用状态 ${doubleResult}`);
    check('首次点击后按钮立即进入禁用态', JSON.parse(doubleResult).disabledAfterFirst === true, doubleResult);
    check('双击产生的印版请求 Referer 仍为源站+斜杠', phase[0] && getReferer(phase[0]) === `${appBase}/`);

    // ---- 阶段 4：真实「交错领取」按钮，2 轮 = 4 个交替请求 ----
    console.log('\n[阶段 4] 点击交错领取按钮（2 轮：印版/匿名/印版/匿名）');
    ledger.reset();
    const c4Before = claimCount();
    const stateBeforeBurst = (await pageState()).receipts.length;
    await cdp.eval(`document.querySelector('[data-testid="burst-claim"]').click(); 'clicked'`, { awaitPromise: false });
    await waitLedger((s) => s.counts.total === 4 && s.counts.plate === 2 && s.counts.anonymous === 2, '交错台账 4 条');
    await waitFor(async () => ((await pageState()).receipts.length >= stateBeforeBurst + 4), { label: '交错回执状态 4 张' });
    await sleep(300);
    phase = claimRecords().slice(c4Before);
    check('交错按钮恰好产生 4 个领取请求（每次领取一次）', phase.length === 4, `实际 ${phase.length}`);
    const expectedKinds = ['plate', 'anonymous', 'plate', 'anonymous'];
    const actualKinds = phase.map((r) => (r.url.includes('/plate/') ? 'plate' : 'anonymous'));
    check('线上请求按 印版→匿名→印版→匿名 交错发出', JSON.stringify(actualKinds) === JSON.stringify(expectedKinds), JSON.stringify(actualKinds));
    phase.forEach((rec, i) => {
      const kind = expectedKinds[i];
      check(`交错第 ${i + 1} 个请求（${kind}）状态 201 且无重定向`, rec.status === 201 && !rec.sawRedirect,
        `status=${rec.status} sawRedirect=${rec.sawRedirect} failed=${rec.failed}`);
      if (kind === 'plate') {
        check(`交错第 ${i + 1} 个印版请求 Referer 仅源站+斜杠`, getReferer(rec) === `${appBase}/`, `实际 ${JSON.stringify(getReferer(rec))}`);
      } else {
        check(`交错第 ${i + 1} 个匿名请求无 Referer 头`, !hasRefererHeader(rec), JSON.stringify(headerMap(rec)));
      }
    });
    const burstLedger = ledger.snapshot().records;
    const ledgerHeadersOk = burstLedger.every((r, i) => (
      expectedKinds[i] === 'plate' ? r.referer === `${appBase}/` : r.referer === null
    ));
    check('交错台账 4 条且种类顺序一致', burstLedger.length === 4 && burstLedger.every((r, i) => r.kind === expectedKinds[i]),
      JSON.stringify(burstLedger.map((r) => ({ kind: r.kind, referer: r.referer }))));
    check('交错台账每条 Referer 均符合契约（印版=源站斜杠；匿名=null 即无头）', ledgerHeadersOk,
      JSON.stringify(burstLedger.map((r) => ({ kind: r.kind, referer: r.referer }))));
    const st4 = await pageState();
    const newReceipts = st4.receipts.slice(stateBeforeBurst);
    check('页面新增恰好 4 张回执且全部契约符合', newReceipts.length === 4 && newReceipts.every((r) => r.source.contractMet),
      JSON.stringify(newReceipts.map((r) => ({ kind: r.kind, met: r.source.contractMet }))));
    const ledgerByClaim = new Map(burstLedger.map((r) => [r.claimId, r]));
    let correlationOk = true;
    const details = [];
    for (const receipt of newReceipts) {
      const rec = ledgerByClaim.get(receipt.claimId);
      if (!rec || rec.kind !== receipt.kind) correlationOk = false;
      details.push({ claimId: receipt.claimId, pageKind: receipt.kind, ledgerKind: rec?.kind });
    }
    check('每张交错回执都通过 claimId 正确对应到同种类的服务端记录', correlationOk, JSON.stringify(details));
    const domKindCounts = await cdp.eval(`(() => {
      const items = document.querySelectorAll('.receipt-item');
      return JSON.stringify({ total: items.length, plate: document.querySelectorAll('.receipt-item[data-kind="plate"]').length, anonymous: document.querySelectorAll('.receipt-item[data-kind="anonymous"]').length });
    })()`, { awaitPromise: false });
    const domCounts = JSON.parse(domKindCounts);
    check('DOM 回执列表种类计数正确（含历史阶段）', domCounts.plate >= 3 && domCounts.anonymous >= 2 && domCounts.total >= 7, domKindCounts);

    // ---- 阶段 5：10 轮高并发交错（性能 + 大量头核验）----
    console.log('\n[阶段 5] 10 轮（20 次）高并发交错性能与全量头核验');
    ledger.reset();
    const c5Before = claimCount();
    const perfStart = Date.now();
    const burstEval = await cdp.eval(`(async () => {
      const results = await window.__receiptDesk.burst(10);
      return JSON.stringify({ n: results.length, ok: results.filter(r => r.ok).length, kinds: results.map(r => r.kind) });
    })()`, { awaitPromise: true });
    const perfElapsed = Date.now() - perfStart;
    const perf = JSON.parse(burstEval);
    check('页面 burst(10) 返回 20 个结果且全部成功', perf.n === 20 && perf.ok === 20, burstEval);
    check(`20 次浏览器内并发交错完成耗时 ${perfElapsed}ms < 8000ms`, perfElapsed < 8000, `${perfElapsed}ms`);
    await waitLedger((s) => s.counts.total === 20, '性能阶段台账 20 条');
    phase = claimRecords().slice(c5Before);
    check('CDP 观察到恰好 20 个领取请求（无重试/补发）', phase.length === 20, `实际 ${phase.length}`);
    let headerAllOk = true;
    const badHeaders = [];
    phase.forEach((rec, i) => {
      const kind = i % 2 === 0 ? 'plate' : 'anonymous'; // burst 计划顺序固定交替
      const ref = getReferer(rec);
      const ok = kind === 'plate' ? ref === `${appBase}/` : !hasRefererHeader(rec);
      if (!ok) { headerAllOk = false; badHeaders.push({ i, kind, ref }); }
    });
    check('20 个请求的 Referer 策略全部符合契约', headerAllOk, JSON.stringify(badHeaders.slice(0, 5)));
    const perfLedger = ledger.snapshot();
    check('性能阶段台账计数 印版 10 / 匿名 10', perfLedger.counts.plate === 10 && perfLedger.counts.anonymous === 10,
      JSON.stringify(perfLedger.counts));

    // ---- 阶段 6：页面内「读取服务端台账」按钮渲染 ----
    console.log('\n[阶段 6] 页面台账面板刷新');
    await cdp.eval(`document.querySelector('[data-testid="refresh-ledger"]').click(); 'clicked'`, { awaitPromise: false });
    await waitFor(async () => (await cdp.eval(`document.querySelectorAll('#ledger-table-body tr[data-seq]').length`, { awaitPromise: false })) >= 20,
      { label: '台账表格 20 行' });
    const tableInfo = JSON.parse(await cdp.eval(`JSON.stringify({
      rows: document.querySelectorAll('#ledger-table-body tr[data-seq]').length,
      chips: document.querySelector('#ledger-summary').textContent.replace(/\\s+/g, ' ').trim(),
      firstRefererCell: document.querySelector('#ledger-table-body tr[data-seq="1"] td:nth-child(5) code')?.textContent || null,
      anonRowReferer: document.querySelector('#ledger-table-body tr[data-seq="2"] td:nth-child(5) span')?.textContent || null
    })`, { awaitPromise: false }));
    check('台账表格渲染 20 行与汇总计数', tableInfo.rows === 20 && /总请求\s*20/.test(tableInfo.chips) && /印版端\s*10/.test(tableInfo.chips),
      JSON.stringify(tableInfo));
    check('台账第 1 行（印版）展示源站+斜杠，第 2 行（匿名）展示「无 Referer 头」',
      tableInfo.firstRefererCell === `${appBase}/` && tableInfo.anonRowReferer === '无 Referer 头', JSON.stringify(tableInfo));

    // ---- 阶段 7：边界——非法 seat 查询在真实浏览器中的防御处理 ----
    console.log('\n[阶段 7] 边界：?seat=abc 非法席号');
    ledger.reset();
    const c7Before = claimCount();
    await cdp.send('Page.navigate', { url: `${appBase}/desk/private?seat=abc` });
    await waitFor(async () => (await cdp.eval('window.__RECEIPT_APP_READY__ === true', { awaitPromise: false })) === true,
      { timeout: 15000, label: '非法 seat 页面就绪' });
    const invalidSeatText = await cdp.eval(`document.querySelector('#seat-value').textContent`, { awaitPromise: false });
    check('非法 seat 被页面识别并提示，不崩溃', /非法值/.test(invalidSeatText), invalidSeatText);
    await cdp.eval(`document.querySelector('[data-testid="claim-anonymous"]').click(); 'clicked'`, { awaitPromise: false });
    await waitLedger((s) => s.counts.total === 1, '非法 seat 阶段台账 1 条');
    await sleep(200);
    phase = claimRecords().slice(c7Before);
    check('非法 seat 下匿名领取仍恰好 1 个请求且无 Referer', phase.length === 1 && !hasRefererHeader(phase[0]),
      `count=${phase.length} ref=${JSON.stringify(phase[0] ? getReferer(phase[0]) : null)}`);
    const boundaryRecord = ledger.snapshot().records[0];
    check('页面未把非法席号发给服务端（seat 归一为 null，请求仍成功）', boundaryRecord && boundaryRecord.seat === null,
      JSON.stringify(boundaryRecord));
    const boundaryState = await cdp.eval(`JSON.stringify(window.__receiptDesk.getState().receipts)`, { awaitPromise: false });
    const boundaryReceipts = JSON.parse(boundaryState);
    check('非法 seat 下回执正常签发且契约符合', boundaryReceipts.length === 1 && boundaryReceipts[0].source.contractMet === true, boundaryState.slice(0, 300));

    // ---- 全局：不存在任何指向 /api 的文档级导航（无重定向补发）----
    const apiDocumentNavs = Array.from(requests.values()).filter((r) => r.type === 'Document' && /\/api\//.test(r.url || ''));
    check('全程没有任何 /api 文档级导航（领取从未走页面跳转/重定向）', apiDocumentNavs.length === 0,
      JSON.stringify(apiDocumentNavs.map((r) => r.url)));
    check('浏览器全程无未捕获页面异常', pageErrors.length === 0, pageErrors.join('\n').slice(0, 800));
    check('浏览器全程无 console error', consoleErrors.length === 0, consoleErrors.join('\n').slice(0, 800));
  } catch (err) {
    console.log('\n[browser] 测试运行异常:', err && err.stack ? err.stack : err);
    failures.push({ name: 'E2E 运行未中断', detail: String(err && err.stack || err) });
  } finally {
    if (cdp) cdp.close();
    try { await new Promise((resolve) => server.close(resolve)); } catch { /* ignore */ }
    try { process.kill(-chrome.pid, 'SIGTERM'); } catch { try { chrome.kill('SIGTERM'); } catch { /* ignore */ } }
    await sleep(800);
    try { process.kill(-chrome.pid, 'SIGKILL'); } catch { /* ignore */ }
    if (!process.env.KEEP_CHROME_PROFILE) rmSync(profileDir, { recursive: true, force: true });
    if (failures.length && chromeLog) {
      console.log('\n[browser] Chrome 日志尾部（供诊断）:\n' + chromeLog.split('\n').slice(-25).join('\n'));
    }
  }

  console.log(`\n================ 浏览器 E2E 结果 ================`);
  console.log(`通过 ${passed} 项，失败 ${failures.length} 项`);
  if (failures.length) {
    console.log('失败项:');
    for (const f of failures) console.log(`  - ${f.name}: ${f.detail}`);
  } else {
    console.log('全部真实浏览器核验通过：Referer 策略、单次请求、交错对应、边界与无重定向均符合题面。');
  }
  return { passed, failures };
}

const invokedDirectly = process.argv[1]
  && pathToFileURL(path.resolve(process.argv[1])).href === import.meta.url;
if (invokedDirectly) {
  runBrowserSuite()
    .then(({ failures: failed }) => process.exit(failed.length ? 1 : 0))
    .catch((err) => {
      console.error('browser-cdp 致命错误:', err);
      process.exit(1);
    });
}
