'use strict';

/*!
 * 校样台 · 零依赖浏览器核验器（Node ≥ 22，使用内置 http / WebSocket / fetch）
 *
 * 做两件事：
 *  A. 启动仅绑定 127.0.0.1 的静态服务，用本机 Chrome（headless）打开
 *     tests/browser-check.html，等待 window.__BROWSER_TEST_RESULT__ 并打印结果；
 *  B. 另开导航直接打开 index.html?count=6，在 CDP 层监听 Page.frameNavigated
 *     （与应用自身计数相互独立），用真实 CDP 鼠标点击“页尾卡片的提到最前”按钮，
 *     再跑 60 次调整，断言首次载入基线之后 subpage.html 帧导航事件为 0。
 *
 * 全程只访问 localhost；不安装任何依赖。
 * 用法：node tests/cdp-run.cjs   （或 bash tests/run.sh）
 */

const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const { spawn } = require('node:child_process');

const ROOT = path.resolve(__dirname, '..');
const CHROME_CANDIDATES = [
  process.env.CHROME_BIN,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/usr/bin/google-chrome',
  '/usr/bin/google-chrome-stable',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser'
].filter(Boolean);

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.md': 'text/markdown; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon'
};

function log(msg) { console.log(msg); }
function err(msg) { console.error(msg); }

function startStaticServer() {
  return new Promise((resolve, reject) => {
    const server = http.createServer((req, res) => {
      try {
        const urlPath = decodeURIComponent(req.url.split('?')[0].split('#')[0]);
        let rel = urlPath === '/' ? '/index.html' : urlPath;
        const filePath = path.normalize(path.join(ROOT, rel));
        if (!filePath.startsWith(ROOT + path.sep) && filePath !== ROOT) {
          res.writeHead(403); res.end('Forbidden'); return;
        }
        fs.readFile(filePath, (readErr, data) => {
          if (readErr) {
            res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
            res.end('Not found: ' + rel);
            return;
          }
          res.writeHead(200, {
            'Content-Type': MIME[path.extname(filePath).toLowerCase()] || 'application/octet-stream',
            'Cache-Control': 'no-store'
          });
          res.end(data);
        });
      } catch (e) {
        res.writeHead(500); res.end(String(e));
      }
    });
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => resolve(server));
  });
}

function findChrome() {
  for (const bin of CHROME_CANDIDATES) {
    try { if (fs.existsSync(bin)) return bin; } catch (_) {}
  }
  return null;
}

function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

async function waitForFile(file, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      if (fs.existsSync(file)) {
        const txt = fs.readFileSync(file, 'utf8').trim();
        if (txt) return txt;
      }
    } catch (_) {}
    await sleep(100);
  }
  throw new Error('等待文件超时：' + file);
}

class CdpClient {
  constructor(wsUrl) {
    this.wsUrl = wsUrl;
    this.ws = null;
    this.nextId = 1;
    this.pending = new Map();
    this.eventListeners = [];
    this.consoleMessages = [];
    this.exceptions = [];
    this.frameNavigated = [];
  }

  connect() {
    return new Promise((resolve, reject) => {
      const ws = new WebSocket(this.wsUrl);
      this.ws = ws;
      const timer = setTimeout(() => reject(new Error('CDP WebSocket 连接超时')), 15000);
      ws.addEventListener('open', () => { clearTimeout(timer); resolve(); });
      ws.addEventListener('error', (e) => { clearTimeout(timer); reject(new Error('CDP WebSocket 错误: ' + (e.message || 'unknown'))); });
      ws.addEventListener('message', (ev) => {
        let msg;
        try { msg = JSON.parse(ev.data); } catch (_) { return; }
        if (msg.id && this.pending.has(msg.id)) {
          const p = this.pending.get(msg.id);
          this.pending.delete(msg.id);
          if (msg.error) p.reject(new Error(msg.error.message || JSON.stringify(msg.error)));
          else p.resolve(msg.result);
          return;
        }
        if (msg.method) this.handleEvent(msg);
      });
    });
  }

  handleEvent(msg) {
    if (msg.method === 'Page.frameNavigated') {
      const f = msg.params.frame || {};
      this.frameNavigated.push({ id: f.id, parentId: f.parentId || null, url: f.url || '', at: Date.now() });
    } else if (msg.method === 'Runtime.consoleAPICalled') {
      const args = (msg.params.args || []).map((a) => a.value != null ? a.value : (a.description || a.type));
      this.consoleMessages.push({ type: msg.params.type, text: args.join(' ') });
    } else if (msg.method === 'Runtime.exceptionThrown') {
      const d = msg.params.exceptionDetails || {};
      this.exceptions.push(d.text + ' ' + (d.exception && d.exception.description || ''));
    }
    this.eventListeners.forEach((fn) => { try { fn(msg); } catch (_) {} });
  }

  send(method, params) {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params: params || {} }));
    });
  }

  async evalJson(expression, awaitPromise) {
    const r = await this.send('Runtime.evaluate', {
      expression,
      returnByValue: true,
      awaitPromise: !!awaitPromise,
      timeout: 60000
    });
    if (r.exceptionDetails) {
      throw new Error('页面求值异常: ' + JSON.stringify(r.exceptionDetails.exception && r.exceptionDetails.exception.description || r.exceptionDetails.text));
    }
    const val = r.result && r.result.value;
    if (typeof val === 'string') {
      try { return JSON.parse(val); } catch (_) { return val; }
    }
    return val;
  }

  close() {
    try { this.ws && this.ws.close(); } catch (_) {}
  }
}

async function launchChrome(chromeBin, profileDir) {
  const args = [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--remote-debugging-port=0',
    '--user-data-dir=' + profileDir,
    '--window-size=1440,1000',
    '--no-sandbox',
    '--disable-dev-shm-usage',
    'about:blank'
  ];
  const child = spawn(chromeBin, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  let stderr = '';
  child.stderr.on('data', (d) => { stderr += d.toString(); });
  child.stdout.on('data', () => {});
  child.on('exit', (code) => { if (code !== 0 && code !== null) log('[chrome] 退出码 ' + code); });

  const portFile = path.join(profileDir, 'DevToolsActivePort');
  const portText = await waitForFile(portFile, 20000);
  const cdpPort = Number(portText.split('\n')[0].trim());
  if (!cdpPort) throw new Error('无法从 DevToolsActivePort 读取端口');

  const listUrl = 'http://127.0.0.1:' + cdpPort + '/json/list';
  let targets = null;
  const deadline = Date.now() + 15000;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(listUrl);
      targets = await res.json();
      if (Array.isArray(targets) && targets.length) break;
    } catch (_) {}
    await sleep(200);
  }
  const page = (targets || []).find((t) => t.type === 'page' && t.webSocketDebuggerUrl) || (targets || [])[0];
  if (!page || !page.webSocketDebuggerUrl) {
    throw new Error('未找到 Chrome page 调试目标；stderr 尾部：' + stderr.slice(-800));
  }
  const client = new CdpClient(page.webSocketDebuggerUrl);
  await client.connect();
  await client.send('Page.enable');
  await client.send('Runtime.enable');
  return { child, client, cdpPort, stderr: () => stderr };
}

async function waitForBrowserResult(client, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  let last = null;
  while (Date.now() < deadline) {
    try {
      const done = await client.evalJson('!!window.__BROWSER_TEST_DONE__');
      if (done === true) {
        return await client.evalJson('JSON.stringify(window.__BROWSER_TEST_RESULT__)');
      }
    } catch (e) { last = e; }
    await sleep(800);
  }
  throw new Error('等待浏览器核验结果超时' + (last ? '：' + last.message : ''));
}

async function runCdpFrameVerification(client, serverOrigin) {
  log('\n----- B. CDP 层独立帧导航核验（index.html?count=6，真实鼠标点击） -----');
  client.frameNavigated.length = 0;

  await client.send('Page.navigate', { url: serverOrigin + '/index.html?count=6' });
  await sleep(1200);

  // 等待应用与 6 个子页首次载入完成
  const readyDeadline = Date.now() + 30000;
  let ready = false;
  while (Date.now() < readyDeadline) {
    const st = await client.evalJson(`(() => {
      const S = window.__PROOF_STATION__;
      if (!S) return null;
      const s = S.getStats();
      return { total: s.total, ready: s.ready, extraNavs: s.extraNavs, extraLoads: s.extraLoads };
    })()`);
    if (st && st.total === 6 && st.ready === 6) { ready = true; log('应用就绪：' + JSON.stringify(st)); break; }
    await sleep(400);
  }
  if (!ready) throw new Error('CDP 核验：应用未能在 30s 内就绪');

  await client.evalJson(`(async () => { await window.__PROOF_STATION__.whenReady(); return true; })()`, true);
  await sleep(700); // 等齐 CDP 帧事件投递
  client.frameNavigated.length = 0; // 基线：首次载入的帧导航全部不计入

  // 写入 6 份互不相同的合成草稿，并取“当前页尾卡片的提到最前按钮”中心坐标
  const setup = await client.evalJson(`(() => {
    const S = window.__PROOF_STATION__;
    const token = 'CDP' + Date.now().toString(36);
    const drafts = {};
    S.getOrder().forEach((id, i) => {
      drafts[id] = 'CDP独立核验合成草稿 ' + id + ' 标记 ' + token + ' 序号' + i + '；只应留在本页。';
      S.setDraft(id, drafts[id]);
    });
    window.__cdpDrafts = drafts;
    const lastId = S.getOrder()[S.getOrder().length - 1];
    const btn = S.getCardElement(lastId).querySelector('button[data-action="front"]');
    const r = btn.getBoundingClientRect();
    return JSON.stringify({ lastId: lastId, x: r.x + r.width / 2, y: r.y + r.height / 2, orderBefore: S.getOrder() });
  })()`);
  const setupInfo = typeof setup === 'string' ? JSON.parse(setup) : setup;
  log('真实鼠标点击目标：页尾 ' + setupInfo.lastId + ' 的[提到最前] 按钮，坐标 (' +
    setupInfo.x.toFixed(1) + ',' + setupInfo.y.toFixed(1) + ')');

  // 真实 CDP 鼠标事件（isTrusted=true 的点击）
  await client.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: setupInfo.x, y: setupInfo.y });
  await client.send('Input.dispatchMouseEvent', {
    type: 'mousePressed', x: setupInfo.x, y: setupInfo.y, button: 'left', buttons: 1, clickCount: 1
  });
  await client.send('Input.dispatchMouseEvent', {
    type: 'mouseReleased', x: setupInfo.x, y: setupInfo.y, button: 'left', buttons: 0, clickCount: 1
  });
  await sleep(300);

  const afterClick = await client.evalJson(`(() => JSON.stringify(window.__PROOF_STATION__.getOrder()))()`);
  const afterClickOrder = typeof afterClick === 'string' ? JSON.parse(afterClick) : afterClick;
  const clickOk = afterClickOrder[0] === setupInfo.lastId;
  log('真实点击后首位：' + afterClickOrder[0] + '（期望 ' + setupInfo.lastId + '）→ ' + (clickOk ? 'OK' : 'FAIL'));

  // 60 次交替调整（真实按钮点击优先），并核对草稿/几何/计数
  const batch = await client.evalJson(`(() => {
    const S = window.__PROOF_STATION__;
    const actions = ['front','prev','next','back'];
    const t0 = performance.now();
    for (let k = 0; k < 60; k++) {
      const id = 'p' + (1 + (k % 6));
      const action = actions[k % actions.length];
      if (S.getButtonDisabled(id, action)) S.move(id, action);
      else S.clickAction(id, action);
    }
    const ms = performance.now() - t0;
    const order = S.getOrder();
    const geo = S.getVisibleOrder();
    const stats = S.getStats();
    const drafts = window.__cdpDrafts;
    const badDrafts = [];
    Object.keys(drafts).forEach((id) => {
      if (S.getDraft(id) !== drafts[id]) badDrafts.push(id);
    });
    let frameIdentityOk = true;
    order.forEach((id) => {
      const f = S.getFrame(id);
      if (!f || f.dataset.subpageId !== id) frameIdentityOk = false;
    });
    return JSON.stringify({ ms: Math.round(ms), order: order, geo: geo, geoMatch: JSON.stringify(order) === JSON.stringify(geo),
      stats: { extraNavs: stats.extraNavs, extraLoads: stats.extraLoads }, badDrafts: badDrafts, frameIdentityOk: frameIdentityOk });
  })()`);
  const batchInfo = typeof batch === 'string' ? JSON.parse(batch) : batch;
  await sleep(800); // 等待可能迟到的帧导航事件

  // 截图留存最终视觉状态（仅写入工作区 .verify/，供人工/代理目检版式）
  let screenshotPath = null;
  try {
    const shot = await client.send('Page.captureScreenshot', { format: 'png' });
    const dir = path.join(ROOT, '.verify');
    fs.mkdirSync(dir, { recursive: true });
    screenshotPath = path.join(dir, 'board-after-reorder.png');
    fs.writeFileSync(screenshotPath, Buffer.from(shot.data, 'base64'));
    log('已保存最终看板截图：' + path.relative(ROOT, screenshotPath));
  } catch (e) { log('截图失败（不影响核验）：' + e.message); }

  const subNavs = client.frameNavigated.filter((e) => /subpage\.html/.test(e.url));
  const allNavs = client.frameNavigated.slice();
  log('60 次调整耗时 ' + batchInfo.ms + 'ms；几何顺序一致=' + batchInfo.geoMatch +
    '；草稿串页=' + JSON.stringify(batchInfo.badDrafts) + '；iframe 身份=' + batchInfo.frameIdentityOk);
  log('CDP Page.frameNavigated（基线后）：subpage 帧 ' + subNavs.length + ' 次，全部帧 ' + allNavs.length + ' 次');
  if (subNavs.length) {
    subNavs.forEach((e) => log('  导航事件: ' + e.url));
  }

  const ok = clickOk && batchInfo.geoMatch && batchInfo.badDrafts.length === 0 &&
    batchInfo.frameIdentityOk && batchInfo.stats.extraNavs === 0 && batchInfo.stats.extraLoads === 0 &&
    subNavs.length === 0;
  return { ok, clickOk, batchInfo, subNavCount: subNavs.length, allNavs: allNavs.length,
    console: client.consoleMessages.slice(-10), exceptions: client.exceptions.slice(-10) };
}

async function runVerification() {
  const chromeBin = findChrome();
  if (!chromeBin) {
    err('未找到本机 Chrome/Chromium；请改用 `bash serve.sh` 后手动打开 tests/browser-check.html。');
    return 2;
  }
  log('使用浏览器：' + chromeBin);

  const server = await startStaticServer();
  const port = server.address().port;
  const origin = 'http://127.0.0.1:' + port;
  log('本地静态服务：' + origin + '（根目录 ' + ROOT + '）');

  const profileDir = fs.mkdtempSync(path.join(os.tmpdir(), 'proof-station-chrome-'));
  let chrome = null;
  let client = null;
  let exitCode = 0;

  try {
    const launched = await launchChrome(chromeBin, profileDir);
    chrome = launched.child;
    client = launched.client;

    log('\n----- A. 浏览器内全套核验（tests/browser-check.html） -----');
    await client.send('Page.navigate', { url: origin + '/tests/browser-check.html' });
    const result = await waitForBrowserResult(client, 180000);

    log('用例结果：' + result.passed + '/' + result.total + ' 通过；断言 ' + result.assertions + ' 项；总耗时 ' + result.durationMs + 'ms');
    result.cases.forEach((c) => {
      log((c.ok ? '  PASS ' : '  FAIL ') + c.name + ' [' + c.durationMs + 'ms, ' + c.assertions + ' 断言]');
      if (!c.ok) log('         └ ' + (c.error || '').split('\n')[0]);
    });
    const phaseAOk = result.failed === 0 && result.total > 0;
    if (!phaseAOk) exitCode = 1;

    if (client.exceptions.length) {
      log('\n页面未捕获异常（最近 ' + client.exceptions.length + ' 条）：');
      client.exceptions.slice(-8).forEach((e) => log('  ! ' + e.split('\n')[0]));
    }

    const phaseB = await runCdpFrameVerification(client, origin);
    log('\nB 阶段结论：' + (phaseB.ok ? 'PASS ✅（基线后 subpage 帧导航 0 次）' : 'FAIL ❌'));
    if (!phaseB.ok) {
      exitCode = 1;
      if (!phaseB.clickOk) log('  - 真实鼠标点击未把页尾提到首位');
      if (!phaseB.batchInfo.geoMatch) log('  - 几何顺序与状态顺序不一致');
      if (phaseB.batchInfo.badDrafts.length) log('  - 草稿串页：' + JSON.stringify(phaseB.batchInfo.badDrafts));
      if (phaseB.batchInfo.stats.extraNavs !== 0 || phaseB.batchInfo.stats.extraLoads !== 0)
        log('  - 应用自计导航非零：' + JSON.stringify(phaseB.batchInfo.stats));
      if (phaseB.subNavCount !== 0) log('  - CDP 监听到 ' + phaseB.subNavCount + ' 次 subpage 帧导航');
    }
    if (phaseB.exceptions.length) {
      log('B 阶段页面异常：');
      phaseB.exceptions.slice(-8).forEach((e) => log('  ! ' + e.split('\n')[0]));
    }

    log('\n========================================');
    log(exitCode === 0 ? '全部浏览器核验通过 ✅' : '存在核验失败 ❌');
    log('========================================');
    return { exitCode: exitCode, result: result, phaseB: phaseB };
  } catch (e) {
    err('CDP 核验器执行失败：' + (e && e.stack || e));
    return { exitCode: 1, error: String(e && e.stack || e) };
  } finally {
    if (client) client.close();
    if (chrome) {
      try { chrome.kill('SIGTERM'); } catch (_) {}
      await sleep(400);
      try { if (!chrome.killed) chrome.kill('SIGKILL'); } catch (_) {}
    }
    await new Promise((r) => server.close(r));
    try { fs.rmSync(profileDir, { recursive: true, force: true }); } catch (_) {}
  }
}

module.exports = { runVerification: runVerification, findChrome: findChrome };

if (require.main === module) {
  runVerification().then((r) => process.exit(r.exitCode || 0));
}

