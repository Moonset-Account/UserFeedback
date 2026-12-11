#!/usr/bin/env node
// 真实浏览器端到端核验（零第三方依赖）：
//   - 启动 server/serve.mjs（随机端口，真实 HTTP 分块流）；
//   - 启动本机 Google Chrome（headless=new），通过 Chrome DevTools Protocol 驱动页面；
//   - 用 Network 域统计真实响应（请求数 / Content-Length），与页面台账、服务端日志三方核对；
//   - 覆盖题面三条主线 + 前缀不足/非法字节边界 + 快速切签竞态 + 解析性能。
// 运行：node tests/browser.cdp.test.mjs （或 npm run test:browser / npm test）
// 仅访问 127.0.0.1 与本地合成数据。

import { spawn, spawnSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, writeFileSync, mkdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const resultsDir = join(root, 'test-results');
mkdirSync(resultsDir, { recursive: true });

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// ---------------------------------------------------------------------------
// 测试记录
// ---------------------------------------------------------------------------

const checks = [];
const failures = [];
function check(name, cond, detail = '') {
  const ok = Boolean(cond);
  checks.push({ name, ok, detail: detail === '' ? null : String(detail) });
  if (ok) {
    console.log(`  ✓ ${name}`);
  } else {
    failures.push(name);
    console.error(`  ✗ ${name}${detail ? `  -> ${detail}` : ''}`);
  }
}
function group(title) {
  console.log(`\n■ ${title}`);
}

const pageErrors = [];
const consoleErrors = [];
const net = new Map();

// ---------------------------------------------------------------------------
// 前置：构建产物 + 启动服务
// ---------------------------------------------------------------------------

function ensureBuild() {
  const r = spawnSync(process.execPath, [join(root, 'tools', 'build.mjs')], { cwd: root, encoding: 'utf8' });
  if (r.status !== 0) {
    console.error(r.stdout || '');
    console.error(r.stderr || '');
    throw new Error('构建合成产物失败');
  }
}

function startServer() {
  const proc = spawn(process.execPath, [join(root, 'server', 'serve.mjs'), '--port=0'], {
    cwd: root,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let stdout = '';
  let stderr = '';
  const ready = new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('服务启动超时')), 15000);
    proc.stdout.on('data', (chunk) => {
      stdout += chunk.toString();
      const line = stdout.split('\n').find((l) => l.includes('GAOJIAN_SERVER_READY'));
      if (line) {
        clearTimeout(timer);
        try {
          const json = JSON.parse(line.slice(line.indexOf('{')));
          resolve({ proc, port: json.port, url: json.url, stdout, stderr: () => stderr });
        } catch (err) {
          reject(err);
        }
      }
    });
    proc.stderr.on('data', (chunk) => { stderr += chunk.toString(); });
    proc.on('exit', (code) => {
      clearTimeout(timer);
      if (code !== 0) reject(new Error(`服务进程退出 code=${code}\n${stderr}`));
    });
  });
  return ready;
}

function findChrome() {
  const candidates = [
    process.env.CHROME_PATH,
    process.env.CHROME_BIN,
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/opt/homebrew/bin/chromium',
  ].filter(Boolean);
  return candidates.find((p) => existsSync(p)) || null;
}

function waitForFile(file, timeoutMs = 10000) {
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolve, reject) => {
    const tick = () => {
      if (existsSync(file)) return resolve();
      if (Date.now() > deadline) return reject(new Error(`等待文件超时: ${file}`));
      setTimeout(tick, 80);
    };
    tick();
  });
}

// ---------------------------------------------------------------------------
// 最小 CDP 客户端（基于 Node 24 内置 WebSocket，零依赖）
// ---------------------------------------------------------------------------

class CdpClient {
  constructor(wsUrl) {
    this.wsUrl = wsUrl;
    this.ws = null;
    this.nextId = 1;
    this.pending = new Map();
    this.handlers = new Set();
  }

  connect() {
    return new Promise((resolve, reject) => {
      if (typeof WebSocket !== 'function') {
        reject(new Error('当前 Node 没有全局 WebSocket（需要 Node >= 22，本机为 Node 24）'));
        return;
      }
      const ws = new WebSocket(this.wsUrl);
      this.ws = ws;
      const openTimer = setTimeout(() => reject(new Error('CDP WebSocket 连接超时')), 15000);
      ws.addEventListener('open', () => {
        clearTimeout(openTimer);
        resolve();
      });
      ws.addEventListener('error', (err) => {
        clearTimeout(openTimer);
        reject(new Error('CDP WebSocket 错误: ' + (err && err.message ? err.message : String(err))));
      });
      ws.addEventListener('message', (event) => {
        const raw = typeof event.data === 'string' ? event.data : Buffer.from(event.data).toString();
        let msg;
        try { msg = JSON.parse(raw); } catch { return; }
        if (msg.id && this.pending.has(msg.id)) {
          const { resolve: res, reject: rej, timer } = this.pending.get(msg.id);
          clearTimeout(timer);
          this.pending.delete(msg.id);
          if (msg.error) rej(new Error(`CDP ${msg.method || ''}: ${msg.error.message || JSON.stringify(msg.error)}`));
          else res(msg.result);
        } else if (msg.method) {
          for (const handler of this.handlers) {
            try { handler(msg.method, msg.params || {}); } catch { /* 收集器异常不影响主流程 */ }
          }
        }
      });
    });
  }

  send(method, params = {}, timeoutMs = 30000) {
    const id = this.nextId += 1;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`CDP 命令超时: ${method}`));
      }, timeoutMs);
      this.pending.set(id, { resolve, reject, timer });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  onEvent(handler) {
    this.handlers.add(handler);
    return () => this.handlers.delete(handler);
  }

  close() {
    try { this.ws && this.ws.close(); } catch { /* noop */ }
  }
}

// ---------------------------------------------------------------------------
// 页面驱动辅助
// ---------------------------------------------------------------------------

async function evalJs(cdp, expression) {
  const result = await cdp.send('Runtime.evaluate', {
    expression,
    awaitPromise: true,
    returnByValue: true,
    timeout: 25000,
  });
  if (result.exceptionDetails) {
    const ed = result.exceptionDetails;
    throw new Error('页面 JS 异常: ' + (ed.exception && ed.exception.description ? ed.exception.description : ed.text || JSON.stringify(ed)));
  }
  return result.result ? result.result.value : undefined;
}

async function waitForEval(cdp, predicateExpression, { timeout = 20000, interval = 80, label = '' } = {}) {
  const wrapped = `(async () => { try { return Boolean(${predicateExpression}); } catch (e) { return 'EXC:' + (e && e.message); } })()`;
  const deadline = Date.now() + timeout;
  let last = null;
  while (Date.now() < deadline) {
    last = await evalJs(cdp, wrapped);
    if (last === true) return true;
    await sleep(interval);
  }
  throw new Error(`等待条件超时[${label || predicateExpression}]，末次值=${JSON.stringify(last)}`);
}

function packageRequests(summary) {
  const all = [...net.values()];
  const pick = (re) => all.filter((r) => re.test(r.url));
  return {
    a: pick(/\/packages\/reader-a\.pkg(?:\?|$)/),
    b: pick(/\/packages\/reader-b\.pkg(?:\?|$)/),
    all,
  };
}

const MARKER_BY_TAB = {
  a1: 'A-ALPHA',
  a2: 'A-BETA',
  b1: 'B-GAMMA',
  a3: 'A-ALPHA',
  b2: 'B-DELTA',
  'race-a': 'A-BETA',
  'race-b': 'B-GAMMA',
  e1: 'EDGE-SHORT',
  e2: 'EDGE-BAD-KIND',
  e3: 'EDGE-BAD-MAGIC',
};
const ALL_MARKERS = ['A-ALPHA', 'A-BETA', 'B-GAMMA', 'B-DELTA', 'EDGE-SHORT', 'EDGE-BAD-KIND', 'EDGE-BAD-MAGIC'];

// ---------------------------------------------------------------------------
// 主流程
// ---------------------------------------------------------------------------

async function main() {
  let server = null;
  let chromeProc = null;
  let userDir = null;
  let cdp = null;
  let chromeStderr = '';
  try {
  ensureBuild();
  server = await startServer();
  const BASE = server.url;
  console.log(`本地服务: ${BASE}`);

  const chromePath = findChrome();
  if (!chromePath) throw new Error('未找到 Google Chrome / Chromium，可用 CHROME_PATH 指定可执行文件');
  console.log(`浏览器: ${chromePath}`);

  userDir = mkdtempSync(join(tmpdir(), 'gaojian-cdp-'));
  chromeProc = spawn(chromePath, [
    '--headless=new',
    '--disable-gpu',
    '--disable-dev-shm-usage',
    '--window-size=1440,1000',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-sync',
    '--mute-audio',
    `--user-data-dir=${userDir}`,
    '--remote-debugging-port=0',
    '--remote-allow-origins=*',
    'about:blank',
  ], { stdio: ['ignore', 'pipe', 'pipe'] });
  chromeProc.stdout.on('data', () => { /* 消费管道，避免阻塞 */ });
  chromeProc.stderr.on('data', (c) => { chromeStderr += c.toString(); });

  const startedAt = Date.now();
  let report = null;

    await waitForFile(join(userDir, 'DevToolsActivePort'), 15000);
    const cdpPort = Number(readFileSync(join(userDir, 'DevToolsActivePort'), 'utf8').split('\n')[0]);
    let list = null;
    for (let attempt = 0; attempt < 30 && !list; attempt += 1) {
      try {
        list = await fetch(`http://127.0.0.1:${cdpPort}/json/list`).then((r) => r.json());
      } catch {
        await sleep(150);
      }
    }
    const pageTarget = list && list.find((t) => t.type === 'page' && t.webSocketDebuggerUrl);
    if (!pageTarget) throw new Error('未找到 Chrome page 目标: ' + JSON.stringify((list || []).map((t) => ({ type: t.type, url: t.url }))));

    cdp = new CdpClient(pageTarget.webSocketDebuggerUrl);
    await cdp.connect();
    await cdp.send('Runtime.enable');
    await cdp.send('Page.enable');
    await cdp.send('Network.enable');
    await cdp.send('Log.enable');

    cdp.onEvent((method, params) => {
      if (method === 'Network.requestWillBeSent') {
        net.set(params.requestId, {
          url: params.request.url,
          method: params.request.method,
          type: params.type,
          status: null,
          contentLength: null,
          encodedDataLength: null,
          failed: false,
        });
      } else if (method === 'Network.responseReceived') {
        const rec = net.get(params.requestId);
        if (rec) {
          rec.status = params.response.status;
          const headers = params.response.headers || {};
          const cl = headers['Content-Length'] || headers['content-length'];
          rec.contentLength = cl ? Number(cl) : null;
          rec.mime = params.response.mimeType;
        }
      } else if (method === 'Network.loadingFinished') {
        const rec = net.get(params.requestId);
        if (rec) rec.encodedDataLength = params.encodedDataLength || null;
      } else if (method === 'Network.loadingFailed') {
        const rec = net.get(params.requestId);
        if (rec) rec.failed = true;
      } else if (method === 'Runtime.exceptionThrown') {
        const ed = params.exceptionDetails;
        pageErrors.push(ed.exception && ed.exception.description ? ed.exception.description : ed.text || JSON.stringify(ed));
      } else if (method === 'Runtime.consoleAPICalled' && params.type === 'error') {
        consoleErrors.push(params.args.map((a) => a.value || a.description || '').join(' '));
      } else if (method === 'Log.entryAdded' && params.entry && params.entry.level === 'error') {
        consoleErrors.push(`[Log] ${params.entry.source}: ${params.entry.text}`);
      }
    });

    await cdp.send('Page.navigate', { url: `${BASE}/index.html?cdp=1` });
    await waitForEval(cdp, 'window.GaoJian && window.GaoJian.ready === true', { timeout: 20000, label: 'GaoJian ready' });
    const chromeVersion = await fetch(`http://127.0.0.1:${cdpPort}/json/version`).then((r) => r.json()).catch(() => ({ Browser: 'unknown' }));

    // 所有页面请求必须只指向本机（合规：合成输入 + localhost）。
    const externalReqs = () => [...net.values()].filter((r) => !/^https?:\/\/127\.0\.0\.1:\d+\//.test(r.url) && !r.url.startsWith('data:') && !r.url.startsWith('blob:') && !r.url.startsWith('about:'));

    // =====================================================================
    group('场景一：冷开两张 A 稿，前缀同期到达、第三字节延迟');
    // =====================================================================
    await evalJs(cdp, 'GaoJian.resetAll()');
    await evalJs(cdp, `GaoJian.openTab({ id:'a1', title:'A 稿·晨风笺', docId:'a-alpha', schedule:{ preset:'prefix2', hold:1200, step:90, chunk:40 } })`);
    await evalJs(cdp, `GaoJian.openTab({ id:'a2', title:'A 稿·夜雨笺', docId:'a-beta', schedule:{ preset:'prefix2', hold:1200, step:90, chunk:40 } })`);
    await evalJs(cdp, `GaoJian.switchTab('a1')`);

    await waitForEval(
      cdp,
      `GaoJian.state().tabs.every(t => t.phase==='awaiting-prefix' && t.prefixBytes===2)`,
      { timeout: 8000, label: '两页签都只收到 50 51' },
    );
    await sleep(250); // 仍处于 1200ms 的第三字节等待窗内

    const blankA1 = await evalJs(cdp, `GaoJian.paperText('a1')`);
    const blankA2 = await evalJs(cdp, `GaoJian.paperText('a2')`);
    check('第三字节未到：A1 纸面完全空白', blankA1 === '', JSON.stringify(blankA1));
    check('第三字节未到：A2 纸面完全空白', blankA2 === '', JSON.stringify(blankA2));

    const earlyState = await evalJs(cdp, `GaoJian.state().tabs.map(t=>({id:t.id,phase:t.phase,prefixBytes:t.prefixBytes,kind:t.kind}))`);
    check('两页签状态均为 awaiting-prefix / 2 字节 / kind=null',
      Array.isArray(earlyState) && earlyState.length === 2 && earlyState.every((t) => t.phase === 'awaiting-prefix' && t.prefixBytes === 2 && t.kind === null),
      JSON.stringify(earlyState));

    const earlyPkgs = packageRequests();
    check('前缀未知期间没有任何阅读包网络请求', earlyPkgs.a.length === 0 && earlyPkgs.b.length === 0,
      `A=${earlyPkgs.a.length} B=${earlyPkgs.b.length}`);

    // 等待两份 A 稿各自首行可见并完整结束
    await waitForEval(cdp, `GaoJian.state().tabs.every(t => t.lines.length >= 1)`, { timeout: 20000, label: '两张 A 稿首行可见' });
    const firstLineTimes = await evalJs(cdp, `GaoJian.state().tabs.map(t=>({id:t.id, firstLineMs:t.firstLineMs}))`);
    check('两张 A 稿都产生了首行计时', Array.isArray(firstLineTimes) && firstLineTimes.every((t) => typeof t.firstLineMs === 'number' && t.firstLineMs > 0), JSON.stringify(firstLineTimes));
    await waitForEval(cdp, `GaoJian.state().tabs.every(t => t.phase==='done')`, { timeout: 25000, label: '两张 A 稿流结束' });

    const s1 = await evalJs(cdp, `GaoJian.state()`);
    const a1 = s1.tabs.find((t) => t.id === 'a1');
    const a2 = s1.tabs.find((t) => t.id === 'a2');
    check('A1 首行属于 A-ALPHA 且为第 01 行', !!a1 && a1.lines[0].includes('A-ALPHA') && a1.lines[0].includes('01'), a1 && a1.lines[0]);
    check('A2 首行属于 A-BETA 且为第 01 行', !!a2 && a2.lines[0].includes('A-BETA') && a2.lines[0].includes('01'), a2 && a2.lines[0]);
    check('A1 完整解出 6 行', a1 && a1.lineCount === 6, `lineCount=${a1 && a1.lineCount}`);
    check('A2 完整解出 6 行', a2 && a2.lineCount === 6, `lineCount=${a2 && a2.lineCount}`);
    check('A1 纸面不含任何 B 标记', !a1.paperText.includes('B-GAMMA') && !a1.paperText.includes('B-DELTA'));
    check('A2 纸面不含任何 B 标记', !a2.paperText.includes('B-GAMMA') && !a2.paperText.includes('B-DELTA'));
    check('当前激活页签是 a1 且其面板可见', s1.activeId === 'a1' && a1.hidden === false && a2.hidden === true);

    const pkgs1 = packageRequests();
    check('CDP：reader-a.pkg 恰好 1 个响应', pkgs1.a.length === 1, `count=${pkgs1.a.length}`);
    check('CDP：A 包 HTTP 200', pkgs1.a[0] && pkgs1.a[0].status === 200, JSON.stringify(pkgs1.a[0]));
    check('CDP：A 包响应体 Content-Length 恰为 7168', pkgs1.a[0] && pkgs1.a[0].contentLength === 7168, `cl=${pkgs1.a[0] && pkgs1.a[0].contentLength}`);
    check('CDP：冷开两张 A 全程未请求 reader-b.pkg', pkgs1.b.length === 0, `count=${pkgs1.b.length}`);

    const led1 = await evalJs(cdp, `GaoJian.ledger()`);
    check('页面台账：A 请求 1 次 / 7168 B', led1.totals.A.requests === 1 && led1.totals.A.bytes === 7168, JSON.stringify(led1.totals));
    check('页面台账：B 请求 0 次 / 0 B', led1.totals.B.requests === 0 && led1.totals.B.bytes === 0);

    const srv1 = await fetch(`${BASE}/api/requests`).then((r) => r.json());
    const srvA1 = srv1.entries.filter((e) => e.kind === 'package-A');
    const srvB1 = srv1.entries.filter((e) => e.kind === 'package-B');
    check('服务端台账：A 包 1 条且 bytes=7168', srvA1.length === 1 && srvA1[0].bytes === 7168, JSON.stringify(srvA1));
    check('服务端台账：尚无 B 包记录', srvB1.length === 0);

    await cdp.send('Page.captureScreenshot', { format: 'png' }).then(({ data }) => {
      writeFileSync(join(resultsDir, '01-cold-two-a.png'), Buffer.from(data, 'base64'));
    });

    // =====================================================================
    group('场景二：随后读一份 B 稿，混读累计压 16 KiB 边界');
    // =====================================================================
    await evalJs(cdp, `GaoJian.openTab({ id:'b1', title:'B 稿·密格笺', docId:'b-gamma', schedule:{ preset:'prefix2', hold:1000, step:90, chunk:36 } })`);
    await evalJs(cdp, `GaoJian.switchTab('b1')`);
    await waitForEval(cdp, `GaoJian.state().tabs.find(t=>t.id==='b1').phase==='awaiting-prefix' && GaoJian.state().tabs.find(t=>t.id==='b1').prefixBytes===2`,
      { timeout: 8000, label: 'B 页签前缀等待' });
    await sleep(250);
    const blankB = await evalJs(cdp, `GaoJian.paperText('b1')`);
    check('B 第三字节未到：B 纸面空白', blankB === '', JSON.stringify(blankB));
    const pkgsBeforeB = packageRequests();
    check('B 前缀期仍只有 1 个 A 包、0 个 B 包', pkgsBeforeB.a.length === 1 && pkgsBeforeB.b.length === 0);

    await waitForEval(cdp, `GaoJian.state().tabs.find(t=>t.id==='b1').phase==='done'`, { timeout: 25000, label: 'B 稿完成' });
    const s2 = await evalJs(cdp, `GaoJian.state()`);
    const b1 = s2.tabs.find((t) => t.id === 'b1');
    check('B1 首行含 B-GAMMA 与 42 语义', !!b1 && b1.lines[0].includes('B-GAMMA'), b1 && b1.lines[0]);
    check('B1 完整解出 6 行（长度记录分帧跨块）', b1 && b1.lineCount === 6, `lineCount=${b1 && b1.lineCount}`);
    check('B1 纸面不含 A 标记', !b1.paperText.includes('A-ALPHA') && !b1.paperText.includes('A-BETA'));
    const a1AfterB = await evalJs(cdp, `GaoJian.paperText('a1')`);
    check('读 B 后 A1 纸面内容原样保留且无 B 串入', a1AfterB.includes('A-ALPHA') && !a1AfterB.includes('B-GAMMA'));

    const pkgs2 = packageRequests();
    check('CDP：reader-b.pkg 恰好 1 个响应', pkgs2.b.length === 1, `count=${pkgs2.b.length}`);
    check('CDP：B 包 HTTP 200 且 Content-Length=9216', pkgs2.b[0] && pkgs2.b[0].status === 200 && pkgs2.b[0].contentLength === 9216,
      JSON.stringify(pkgs2.b[0] && { status: pkgs2.b[0].status, cl: pkgs2.b[0].contentLength }));
    check('CDP：A 包仍只 1 个响应（未因读 B 重新请求）', pkgs2.a.length === 1, `count=${pkgs2.a.length}`);
    const cumulative = (pkgs2.a[0] && pkgs2.a[0].contentLength || 0) + (pkgs2.b[0] && pkgs2.b[0].contentLength || 0);
    check('两包正文累计 = 16384 B，满足 ≤ 16 KiB 边界', cumulative === 16384 && cumulative <= 16384, `cumulative=${cumulative}`);

    const led2 = await evalJs(cdp, `GaoJian.ledger()`);
    check('页面台账累计 16384 B 且预算条数据正确', led2.totals.totalBytes === 16384 && led2.totals.A.bytes === 7168 && led2.totals.B.bytes === 9216,
      JSON.stringify(led2.totals));
    const srv2 = await fetch(`${BASE}/api/requests`).then((r) => r.json());
    const srvB2 = srv2.entries.filter((e) => e.kind === 'package-B');
    check('服务端台账：B 包 1 条 / 9216 B，且 A 仍 1 条', srvB2.length === 1 && srvB2[0].bytes === 9216 && srv2.entries.filter((e) => e.kind === 'package-A').length === 1);

    await cdp.send('Page.captureScreenshot', { format: 'png' }).then(({ data }) => {
      writeFileSync(join(resultsDir, '02-mixed-b.png'), Buffer.from(data, 'base64'));
    });

    // =====================================================================
    group('场景三：快速切签竞态 + 慢速多块流，轮询全窗防串字');
    // =====================================================================
    const slow = { preset: 'prefix2', hold: 900, step: 35, chunk: 12 };
    await evalJs(cdp, `GaoJian.openTab({ id:'a3', title:'A 稿·慢流甲', docId:'a-alpha', schedule:{ preset:'prefix2', hold:300, step:30, chunk:12 } })`);
    await evalJs(cdp, `GaoJian.openTab({ id:'b2', title:'B 稿·慢流乙', docId:'b-delta', schedule:{ preset:'prefix2', hold:300, step:30, chunk:10 } })`);
    await evalJs(cdp, `GaoJian.openTab({ id:'race-a', title:'A 稿·竞切', docId:'a-beta', schedule:${JSON.stringify(slow)} })`);
    await evalJs(cdp, `GaoJian.openTab({ id:'race-b', title:'B 稿·竞切', docId:'b-gamma', schedule:${JSON.stringify(slow)} })`);

    const cycleIds = ['race-a', 'race-b', 'a1', 'b1', 'a3', 'b2'];
    const contamination = [];
    const blankViolations = [];
    const pollCount = 0;
    for (let i = 0; i < 26; i += 1) {
      const id = cycleIds[i % cycleIds.length];
      await evalJs(cdp, `GaoJian.switchTab('${id}')`);
      const snap = await evalJs(cdp, `GaoJian.paneSnapshot()`);
      for (const pane of snap.panes) {
        const own = MARKER_BY_TAB[pane.id];
        if (pane.text && own) {
          if (!pane.text.includes(own)) contamination.push({ i, id: pane.id, reason: 'missing-own-marker', text: pane.text.slice(0, 80) });
          for (const marker of ALL_MARKERS) {
            if (marker !== own && pane.text.includes(marker)) {
              contamination.push({ i, id: pane.id, reason: 'foreign-marker', marker, text: pane.text.slice(0, 120) });
            }
          }
        }
        // 前缀未到齐的页签纸面必须为空（竞态期间尤其关键）
        if (pane.phase === 'awaiting-prefix' && pane.text !== '') {
          blankViolations.push({ i, id: pane.id, text: pane.text.slice(0, 120) });
        }
      }
      await sleep(45);
    }
    check(`快速切签轮询 ${26} 轮：无跨格式串字`, contamination.length === 0, JSON.stringify(contamination.slice(0, 3)));
    check('前缀等待中的页签始终空白', blankViolations.length === 0, JSON.stringify(blankViolations.slice(0, 3)));
    await evalJs(cdp, `GaoJian.switchTab('race-a')`);

    await waitForEval(cdp, `GaoJian.state().tabs.every(t => t.phase==='done')`, { timeout: 30000, label: '竞态所有流完成' });
    const raceState = await evalJs(cdp, `GaoJian.state()`);
    const expectedLines = { a1: 6, a2: 6, b1: 6, a3: 6, b2: 4, 'race-a': 6, 'race-b': 6 };
    let lineCountsOk = true;
    const countDetails = [];
    for (const tab of raceState.tabs) {
      const expected = expectedLines[tab.id];
      countDetails.push(`${tab.id}=${tab.lineCount}/${expected ?? '?'}`);
      if (expected != null && tab.lineCount !== expected) lineCountsOk = false;
    }
    check('竞态后每个页签行数与各自语料一致', lineCountsOk, countDetails.join(' '));

    let finalIsolationOk = true;
    const finalDetails = [];
    for (const tab of raceState.tabs) {
      const own = MARKER_BY_TAB[tab.id];
      if (!own) continue;
      const hasOwn = tab.paperText.includes(own);
      const foreign = ALL_MARKERS.filter((m) => m !== own && tab.paperText.includes(m));
      if (!hasOwn || foreign.length) {
        finalIsolationOk = false;
        finalDetails.push(`${tab.id} own=${hasOwn} foreign=[${foreign.join(',')}]`);
      }
    }
    check('最终各窗内容严格归属本页签文档', finalIsolationOk, finalDetails.join(' | '));
    const activeRace = raceState.tabs.find((t) => t.id === 'race-a');
    check('切签结束后激活窗为 race-a 且可见', raceState.activeId === 'race-a' && activeRace.hidden === false);
    await cdp.send('Page.captureScreenshot', { format: 'png' }).then(({ data }) => {
      writeFileSync(join(resultsDir, '03-race-switching.png'), Buffer.from(data, 'base64'));
    });

    // =====================================================================
    group('边界条件：1 字节前缀 / 未知第三字节 / 错误魔数');
    // =====================================================================
    await evalJs(cdp, `GaoJian.openTab({ id:'e1', title:'边界·1字节前缀', docId:'edge-short', schedule:{ preset:'prefix1', hold:900, step:80, chunk:24 } })`);
    await waitForEval(cdp, `GaoJian.state().tabs.find(t=>t.id==='e1').phase==='awaiting-prefix' && GaoJian.state().tabs.find(t=>t.id==='e1').prefixBytes===1`,
      { timeout: 8000, label: 'e1 仅 1 字节' });
    const e1Blank = await evalJs(cdp, `GaoJian.paperText('e1')`);
    check('首块仅 1 字节（只有 50）时纸面空白', e1Blank === '', JSON.stringify(e1Blank));
    await waitForEval(cdp, `GaoJian.state().tabs.find(t=>t.id==='e1').phase==='done'`, { timeout: 15000, label: 'e1 完成' });
    const e1 = await evalJs(cdp, `GaoJian.state().tabs.find(t=>t.id==='e1')`);
    check('e1 补齐后首行出现且含 EDGE-SHORT', e1.lineCount === 1 && e1.lines[0].includes('EDGE-SHORT'), JSON.stringify(e1.lines));

    const pkgBeforeEdge = packageRequests();
    await evalJs(cdp, `GaoJian.openTab({ id:'e2', title:'边界·第三字节43', docId:'edge-bad-kind', schedule:{ preset:'prefix2', hold:200, step:50, chunk:20 } })`);
    await waitForEval(cdp, `GaoJian.state().tabs.find(t=>t.id==='e2').phase==='error'`, { timeout: 10000, label: 'e2 拦截' });
    const e2 = await evalJs(cdp, `GaoJian.state().tabs.find(t=>t.id==='e2')`);
    const e2Text = await evalJs(cdp, `GaoJian.paperText('e2')`);
    check('第三字节 0x43 进入 error 且 code=unknown-kind', e2.phase === 'error' && e2.error && e2.error.code === 'unknown-kind', JSON.stringify(e2.error));
    check('非法格式页签纸面为空（不显示猜测/正文）', e2Text === '', JSON.stringify(e2Text));

    await evalJs(cdp, `GaoJian.openTab({ id:'e3', title:'边界·错误魔数', docId:'edge-bad-magic', schedule:{ preset:'prefix2', hold:200, step:50, chunk:20 } })`);
    await waitForEval(cdp, `GaoJian.state().tabs.find(t=>t.id==='e3').phase==='error'`, { timeout: 10000, label: 'e3 拦截' });
    const e3 = await evalJs(cdp, `GaoJian.state().tabs.find(t=>t.id==='e3')`);
    check('错误魔数 58 51 进入 error 且 code=bad-magic', e3.phase === 'error' && e3.error && e3.error.code === 'bad-magic', JSON.stringify(e3.error));

    const pkgAfterEdge = packageRequests();
    check('三个边界页签均未产生新的阅读包请求（A 缓存复用，非法输入不请求）',
      pkgAfterEdge.a.length === pkgBeforeEdge.a.length && pkgAfterEdge.b.length === pkgBeforeEdge.b.length,
      `before A/B=${pkgBeforeEdge.a.length}/${pkgBeforeEdge.b.length} after=${pkgAfterEdge.a.length}/${pkgAfterEdge.b.length}`);

    await cdp.send('Page.captureScreenshot', { format: 'png' }).then(({ data }) => {
      writeFileSync(join(resultsDir, '04-boundary.png'), Buffer.from(data, 'base64'));
    });

    // =====================================================================
    group('性能自检：2.4 万行合成大稿增量解析');
    // =====================================================================
    const bench = await evalJs(cdp, `GaoJian.runBenchmark()`);
    check('性能基准解出 4000 行、字节数为正、耗时已测量', bench && bench.lines === 4000 && bench.bytes > 100000 && bench.ms > 0, JSON.stringify(bench));
    check('增量解析吞吐 >= 5 MiB/s（headless 宽松阈值）', bench && bench.throughputMBps >= 5, `${bench && bench.throughputMBps.toFixed(2)} MiB/s`);
    console.log(`    性能：${bench.bytes} B / ${bench.lines} 行 / ${bench.ms} ms / ${bench.throughputMBps.toFixed(1)} MiB/s`);

    // =====================================================================
    group('真实 UI 按钮路径：重置 + 「冷开两张 A 稿」');
    // =====================================================================
    await evalJs(cdp, `document.getElementById('btn-reset').click()`);
    await waitForEval(cdp, `GaoJian.state().tabs.length===0`, { timeout: 5000, label: '重置后无页签' });
    const ledReset = await evalJs(cdp, `GaoJian.ledger()`);
    check('重置后页面台账清空', ledReset.entries.length === 0 && ledReset.totals.totalBytes === 0);

    await evalJs(cdp, `document.getElementById('btn-cold-a').click()`);
    await waitForEval(cdp, `GaoJian.state().tabs.length===2 && GaoJian.state().tabs.every(t=>t.phase==='done')`,
      { timeout: 25000, label: '按钮场景两张 A 完成' });
    const btnState = await evalJs(cdp, `GaoJian.state()`);
    const btnLed = await evalJs(cdp, `GaoJian.ledger()`);
    check('按钮路径打开 a1/a2 且首行均可见', btnState.tabs.length === 2 && btnState.tabs.every((t) => t.lineCount === 6 && t.lines[0]),
      btnState.tabs.map((t) => `${t.id}:${t.lineCount}`).join(','));
    check('按钮路径台账：仅 1 个 A 包 7168 B、无 B 包',
      btnLed.totals.A.requests === 1 && btnLed.totals.A.bytes === 7168 && btnLed.totals.B.requests === 0,
      JSON.stringify(btnLed.totals));
    const buttonActiveVisible = await evalJs(cdp, `(() => { const p=document.querySelector('[data-pane-id="a1"]'); const t=document.querySelector('[data-tab-id="a1"]'); return { paneHidden: p ? p.hidden : 'missing', tabActive: t ? t.classList.contains('active') : 'missing' }; })()`);
    check('按钮场景后 a1 面板可见且页签高亮', buttonActiveVisible.paneHidden === false && buttonActiveVisible.tabActive === true, JSON.stringify(buttonActiveVisible));
    await cdp.send('Page.captureScreenshot', { format: 'png' }).then(({ data }) => {
      writeFileSync(join(resultsDir, '05-button-cold-two-a.png'), Buffer.from(data, 'base64'));
    });

    // =====================================================================
    group('合规与页面健康');
    // =====================================================================
    const ext = externalReqs();
    check('页面全部网络请求均指向 127.0.0.1（或 data/blob/about）', ext.length === 0, ext.map((r) => r.url).join(' | '));
    await sleep(300);
    check('浏览器侧无未捕获异常', pageErrors.length === 0, pageErrors.slice(0, 3).join(' || '));
    check('浏览器控制台无 error 级日志（favicon 已内联）', consoleErrors.length === 0, consoleErrors.slice(0, 3).join(' || '));

    // 汇总 CDP 包网络表（报告用）
    const finalPkgs = packageRequests();
    const networkTable = [...finalPkgs.a, ...finalPkgs.b].map((r) => ({
      url: r.url.replace(BASE, ''), status: r.status, contentLength: r.contentLength, failed: r.failed,
    }));

    report = {
      generatedAt: new Date().toISOString(),
      durationMs: Date.now() - startedAt,
      node: process.version,
      chrome: chromeVersion.Browser || chromePath,
      base: BASE,
      totalChecks: checks.length,
      passed: checks.filter((c) => c.ok).length,
      failed: failures.length,
      checks,
      networkPackages: networkTable,
      pageErrors,
      consoleErrors,
      benchmark: bench,
    };
    writeFileSync(join(resultsDir, 'browser-report.json'), JSON.stringify(report, null, 2));

    const md = [];
    md.push('# 稿笺查看器 · 真实浏览器核验报告');
    md.push('');
    md.push(`- 生成时间：${report.generatedAt}`);
    md.push(`- 耗时：${(report.durationMs / 1000).toFixed(1)} s`);
    md.push(`- Node：${report.node}`);
    md.push(`- 浏览器：${report.chrome}`);
    md.push(`- 服务入口：${BASE}`);
    md.push(`- 结论：**${report.passed}/${report.totalChecks} 项检查通过**${failures.length ? `，失败 ${failures.length} 项：${failures.join('；')}` : ''}`);
    md.push('');
    md.push('## 检查项');
    md.push('');
    md.push('| 结果 | 检查 | 细节 |');
    md.push('| --- | --- | --- |');
    for (const c of checks) md.push(`| ${c.ok ? '✅' : '❌'} | ${c.name} | ${c.detail ? String(c.detail).replace(/\|/g, '\\|').slice(0, 220) : ''} |`);
    md.push('');
    md.push('## CDP 观测到的阅读包响应（页面会话累计，含按钮复测）');
    md.push('');
    md.push('| 资源 | 状态 | Content-Length | 失败 |');
    md.push('| --- | --- | --- | --- |');
    for (const r of networkTable) md.push(`| ${r.url} | ${r.status} | ${r.contentLength} | ${r.failed ? 'yes' : 'no'} |`);
    md.push('');
    md.push('## 性能');
    md.push('');
    md.push(`- 合成大稿：${bench.bytes} B，${bench.lines} 行，4 KiB 块喂入，解析 ${bench.ms} ms，吞吐 ${bench.throughputMBps.toFixed(1)} MiB/s。`);
    md.push('');
    md.push('## 截图');
    for (const f of ['01-cold-two-a.png', '02-mixed-b.png', '03-race-switching.png', '04-boundary.png', '05-button-cold-two-a.png']) {
      if (existsSync(join(resultsDir, f))) md.push(`- \`test-results/${f}\``);
    }
    if (pageErrors.length || consoleErrors.length) {
      md.push('');
      md.push('## 页面错误');
      md.push([...pageErrors, ...consoleErrors].map((e) => `- ${e}`).join('\n'));
    }
    writeFileSync(join(resultsDir, 'verification-report.md'), md.join('\n') + '\n');

    console.log(`\n════════════════════════════════════════`);
    console.log(`浏览器核验：${report.passed}/${report.totalChecks} 通过，失败 ${failures.length}`);
    console.log(`报告：test-results/verification-report.md`);
    if (failures.length) {
      console.error('失败项：' + failures.join('；'));
      process.exitCode = 1;
    }
  } catch (err) {
    console.error('\n浏览器测试运行器异常:', err && err.stack ? err.stack : err);
    try {
      writeFileSync(join(resultsDir, 'browser-runner-error.txt'), `${new Date().toISOString()}\n${err && err.stack ? err.stack : String(err)}\n\nchrome stderr:\n${chromeStderr}\n`);
    } catch { /* noop */ }
    process.exitCode = 1;
  } finally {
    if (cdp) cdp.close();
    try { if (chromeProc) chromeProc.kill('SIGTERM'); } catch { /* noop */ }
    try { if (server && server.proc) server.proc.kill('SIGTERM'); } catch { /* noop */ }
    await sleep(300);
    try { if (userDir) rmSync(userDir, { recursive: true, force: true }); } catch { /* noop */ }
    // 给子进程一点退出时间后结束
    setTimeout(() => process.exit(process.exitCode || (failures.length ? 1 : 0)), 500);
  }
}

main().catch((err) => {
  console.error('\n浏览器核验运行器致命错误:', err && err.stack ? err.stack : err);
  try {
    writeFileSync(join(resultsDir, 'browser-runner-error.txt'), `${new Date().toISOString()}\n${err && err.stack ? err.stack : String(err)}\n`);
  } catch { /* noop */ }
  process.exit(1);
});
