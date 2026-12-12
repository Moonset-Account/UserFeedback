#!/usr/bin/env node
/* ============================================================
 * 零依赖真实浏览器核验器（Node >= 22，使用内置 WebSocket/fetch）。
 *
 * 做三件事：
 *   A. 启动本地静态服务（127.0.0.1 随机端口，根目录=workspace），
 *      拉起本机 Chrome/Chromium（headless），打开 tests/tests.html，
 *      收集 12 组用例结果与页面异常；
 *   B. 打开 index.html，用 CDP Input 事件做“真实鼠标拖拽”选中
 *      「乙丙」，再用真实点击触发筛选/恢复按钮，核验原生选区与
 *      getBoundingClientRect 几何（公开样例的用户手势路径）；
 *   C. 打开 index.html?sample=1，核验无交互 URL 钩子的样例报告。
 *
 * 不联网、不安装依赖；可用 CHROME_BIN=/path/to/chrome 指定浏览器。
 * 退出码：0 全部通过；1 有用例/断言失败；3 找不到浏览器。
 * ============================================================ */

import http from 'node:http';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '..');
const PORT_HINT = 0;

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
  '.md': 'text/markdown; charset=utf-8'
};

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function log(line) { console.log(line); }

/* ---------------- 静态服务器 ---------------- */

function startStaticServer() {
  return new Promise((resolve, reject) => {
    const server = http.createServer((req, res) => {
      let pathname;
      try { pathname = new URL(req.url, 'http://127.0.0.1').pathname; }
      catch { res.writeHead(400); return res.end('bad url'); }
      if (pathname === '/') pathname = '/index.html';
      const filePath = path.normalize(path.join(ROOT, decodeURIComponent(pathname)));
      const rel = path.relative(ROOT, filePath);
      if (rel.startsWith('..') || path.isAbsolute(rel)) {
        res.writeHead(403); return res.end('forbidden');
      }
      fs.readFile(filePath, (err, data) => {
        if (err) { res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' }); return res.end('not found: ' + pathname); }
        res.writeHead(200, {
          'Content-Type': MIME[path.extname(filePath)] || 'application/octet-stream',
          'Cache-Control': 'no-store'
        });
        res.end(data);
      });
    });
    server.on('error', reject);
    server.listen(PORT_HINT, '127.0.0.1', () => resolve(server));
  });
}

/* ---------------- 浏览器发现与启动 ---------------- */

function findBrowser() {
  const home = os.homedir();
  const candidates = [
    process.env.CHROME_BIN,
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe'
  ].filter(Boolean);

  // 扫描 Playwright / Puppeteer 本地浏览器缓存（不联网安装，仅发现已有二进制）
  const cacheGlobs = [];
  if (process.platform === 'darwin') {
    cacheGlobs.push(
      path.join(home, 'Library/Caches/ms-playwright'),
      path.join(home, '.cache/ms-playwright'),
      path.join(home, '.cache/puppeteer')
    );
  } else if (process.platform === 'linux') {
    cacheGlobs.push(
      path.join(home, '.cache/ms-playwright'),
      path.join(home, '.cache/puppeteer')
    );
  } else {
    cacheGlobs.push(path.join(home, 'AppData/Local/ms-playwright'));
  }
  const macRel = ['chrome-mac/Chromium.app/Contents/MacOS/Chromium',
    'chrome-mac/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing',
    'chrome-mac/Google Chrome.app/Contents/MacOS/Google Chrome'];
  const linuxRel = ['chrome-linux/chrome', 'chrome-linux64/chrome'];
  const winRel = ['chrome-win/chrome.exe', 'chrome-win64/chrome.exe'];
  for (const cacheDir of cacheGlobs) {
    let versions = [];
    try { versions = fs.readdirSync(cacheDir); } catch { continue; }
    for (const ver of versions) {
      const base = path.join(cacheDir, ver);
      const rels = process.platform === 'darwin' ? macRel : process.platform === 'win32' ? winRel : linuxRel;
      for (const rel of rels) {
        candidates.push(path.join(base, rel));
      }
    }
  }

  for (const p of candidates) {
    try { if (fs.statSync(p).isFile()) return p; } catch { /* next */ }
  }
  // PATH 查找
  const pathDirs = (process.env.PATH || '').split(path.delimiter);
  const names = process.platform === 'win32' ? ['chrome.exe', 'msedge.exe'] : ['google-chrome', 'chromium', 'chromium-browser', 'chrome'];
  for (const dir of pathDirs) {
    for (const name of names) {
      const p = path.join(dir, name);
      try { if (fs.statSync(p).isFile()) return p; } catch { /* next */ }
    }
  }
  return null;
}

function launchChrome(bin) {
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'catalog-cdp-'));
  const args = [
    '--headless=new',
    '--disable-gpu',
    '--no-sandbox',
    '--disable-setuid-sandbox',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--remote-debugging-port=0',
    '--remote-debugging-address=127.0.0.1',
    '--user-data-dir=' + userDataDir,
    '--window-size=1366,860',
    'about:blank'
  ];
  const child = spawn(bin, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  let devtoolsWs = null;
  const onData = (chunk) => {
    const text = chunk.toString();
    const m = text.match(/DevTools listening on (ws:\/\/[^\s]+)/);
    if (m && !devtoolsWs) {
      devtoolsWs = m[1];
      waiter.resolve(devtoolsWs);
    }
  };
  const waiter = {};
  waiter.promise = new Promise((resolve) => { waiter.resolve = resolve; });
  child.stdout.on('data', onData);
  child.stderr.on('data', onData);
  child.on('exit', (code) => { waiter.exitCode = code; });
  return { child, waiter, userDataDir, cleanup() {
    try { child.kill('SIGTERM'); } catch { /* ignore */ }
    try { fs.rmSync(userDataDir, { recursive: true, force: true }); } catch { /* ignore */ }
  } };
}

async function getPageWsUrl(devtoolsWs) {
  const u = new URL(devtoolsWs);
  const base = 'http://' + u.host;
  for (let i = 0; i < 60; i++) {
    try {
      const res = await fetch(base + '/json');
      const targets = await res.json();
      const page = targets.find((t) => t.type === 'page' && t.webSocketDebuggerUrl);
      if (page) return { wsUrl: page.webSocketDebuggerUrl, httpBase: base };
    } catch { /* 尚未就绪 */ }
    await sleep(250);
  }
  throw new Error('无法从 DevTools HTTP 端点获取 page target');
}

/* ---------------- 最小 CDP 客户端 ---------------- */

class CDP {
  constructor(wsUrl) {
    this.wsUrl = wsUrl;
    this.ws = new WebSocket(wsUrl);
    this.nextId = 1;
    this.pending = new Map();
    this.eventListeners = [];
    this.ready = new Promise((resolve, reject) => {
      this.ws.addEventListener('open', resolve, { once: true });
      this.ws.addEventListener('error', (e) => reject(new Error('WebSocket 错误: ' + (e.message || ''))), { once: true });
    });
    this.ws.addEventListener('message', (ev) => {
      let msg;
      try { msg = JSON.parse(ev.data); } catch { return; }
      if (msg.id && this.pending.has(msg.id)) {
        const p = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) p.reject(new Error('CDP ' + msg.id + ' 错误: ' + JSON.stringify(msg.error)));
        else p.resolve(msg.result);
      } else if (msg.method) {
        this.eventListeners.forEach((fn) => { try { fn(msg); } catch { /* listener */ } });
      }
    });
  }
  async connect() { await this.ready; }
  send(method, params = {}) {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  onEvent(fn) { this.eventListeners.push(fn); }
  async eval(expression, { awaitPromise = true } = {}) {
    const r = await this.send('Runtime.evaluate', {
      expression,
      awaitPromise,
      returnByValue: true,
      timeout: 30000
    });
    if (r.exceptionDetails) {
      const ed = r.exceptionDetails;
      throw new Error('页面表达式异常: ' + (ed.exception && ed.exception.description ? ed.exception.description : ed.text));
    }
    return r.result ? r.result.value : undefined;
  }
  async poll(expression, { timeout = 60000, interval = 400, label = 'poll' } = {}) {
    const t0 = Date.now();
    let lastErr = null;
    while (Date.now() - t0 < timeout) {
      try {
        const v = await this.eval(expression);
        if (v) return v;
      } catch (e) { lastErr = e; }
      await sleep(interval);
    }
    throw new Error('等待超时(' + label + ')：' + (lastErr && lastErr.message || ''));
  }
  close() { try { this.ws.close(); } catch { /* ignore */ } }
}

/* ---------------- 各核验阶段 ---------------- */

function collectConsole(cdp) {
  const issues = [];
  cdp.onEvent((msg) => {
    if (msg.method === 'Runtime.consoleAPICalled') {
      const type = msg.params.type;
      const text = (msg.params.args || []).map((a) => a.value !== undefined ? a.value : (a.description || a.type)).join(' ');
      if (type === 'error' || type === 'warning') issues.push('console.' + type + ': ' + text);
    } else if (msg.method === 'Runtime.exceptionThrown') {
      const ed = msg.params.exceptionDetails;
      issues.push('uncaught: ' + (ed.exception && ed.exception.description ? ed.exception.description : ed.text));
    } else if (msg.method === 'Log.entryAdded' && msg.params.entry &&
      (msg.params.entry.level === 'error')) {
      issues.push('log.' + msg.params.entry.source + ': ' + msg.params.entry.text);
    }
  });
  return issues;
}

async function phaseSuite(cdp, baseUrl) {
  log('\n=== A. 浏览器测试套件 tests/tests.html ===');
  await cdp.send('Runtime.enable');
  await cdp.send('Page.enable');
  await cdp.send('Log.enable');
  const issues = collectConsole(cdp);

  await cdp.send('Page.navigate', { url: baseUrl + 'tests/tests.html' });
  const raw = await cdp.poll(
    'window.__TEST_REPORT__ && window.__TEST_REPORT__.finished ? JSON.stringify(window.__TEST_REPORT__) : ""',
    { timeout: 120000, label: '测试套件完成' }
  );
  const report = JSON.parse(raw);
  for (const r of report.results) {
    log((r.ok ? '  PASS ' : '  FAIL ') + r.name + (r.ms != null ? '  (' + r.ms + 'ms)' : ''));
    if (!r.ok) log('         ' + String(r.detail || '').split('\n').slice(0, 4).join('\n         '));
  }
  const iframeErrors = await cdp.eval('JSON.stringify(window.__IFRAME_ERRORS__ || [])');
  const iframeErrList = JSON.parse(iframeErrors);
  if (iframeErrList.length) {
    log('  iframe 错误:');
    iframeErrList.forEach((e) => log('    - ' + e));
  }
  const realIssues = issues.filter((i) => !/ResizeObserver loop/i.test(i));
  if (realIssues.length) {
    log('  浏览器控制台错误/警告:');
    realIssues.slice(0, 20).forEach((i) => log('    · ' + i));
  }
  log('  汇总: ' + report.passed + ' passed / ' + report.failed + ' failed / ' + report.total + ' total');
  return { report, iframeErrList, consoleIssues: realIssues };
}

async function mouseDragSelect(cdp, selectorExpr) {
  const rectJson = await cdp.eval(
    'JSON.stringify((function(){var el=' + selectorExpr + ';var r=el.getBoundingClientRect();' +
    'return {left:r.left,top:r.top,right:r.right,bottom:r.bottom,cx:(r.left+r.right)/2,cy:(r.top+r.bottom)/2};})())'
  );
  const r = JSON.parse(rectJson);
  const x0 = Math.round(r.left + 1);
  const x1 = Math.round(r.right - 1);
  const y = Math.round(r.cy);
  await cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: x0, y });
  await sleep(30);
  await cdp.send('Input.dispatchMouseEvent', { type: 'mousePressed', x: x0, y, button: 'left', buttons: 1, clickCount: 1 });
  await sleep(30);
  for (const x of [Math.round((x0 + x1) / 3), Math.round((2 * (x0 + x1)) / 3), x1]) {
    await cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y, buttons: 1 });
    await sleep(25);
  }
  await cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: x1, y, button: 'left', buttons: 0, clickCount: 1 });
  await sleep(120);
  return r;
}

async function clickElement(cdp, id) {
  const rectJson = await cdp.eval(
    'JSON.stringify((function(){var el=document.getElementById(' + JSON.stringify(id) + ');' +
    'var r=el.getBoundingClientRect();return {cx:r.left+r.width/2,cy:r.top+r.height/2};})())'
  );
  const { cx, cy } = JSON.parse(rectJson);
  const x = Math.round(cx), y = Math.round(cy);
  await cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y });
  await sleep(20);
  await cdp.send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', buttons: 1, clickCount: 1 });
  await sleep(20);
  await cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', buttons: 0, clickCount: 1 });
  await sleep(60);
}

async function waitReportLabel(cdp, label, timeout = 20000) {
  const expr = 'new Promise(function(resolve){' +
    'var t0=Date.now();' +
    'var t=setInterval(function(){' +
    'var r=window.CatalogApp&&CatalogApp.keeper.lastReport;' +
    'if(r&&r.label===' + JSON.stringify(label) + '){clearInterval(t);resolve(JSON.stringify(r));}' +
    'else if(Date.now()-t0>' + timeout + '){clearInterval(t);resolve("");}' +
    '},100);})';
  const raw = await cdp.eval(expr);
  if (!raw) throw new Error('等待报告标签 ' + label + ' 超时');
  return JSON.parse(raw);
}

async function phaseMouseFlow(cdp, baseUrl) {
  log('\n=== B. 真实鼠标拖拽选择 + 真实按钮点击（公开样例手势路径）===');
  await cdp.send('Page.navigate', { url: baseUrl + 'index.html' });
  await cdp.poll('window.CatalogApp && document.getElementById("anchorWord") ? "ready" : ""',
    { timeout: 15000, label: 'index.html 就绪' });

  await cdp.eval('CatalogApp.reset(); CatalogApp.setupCanonicalGeometry(200); "armed"');
  await cdp.eval('new Promise(function(r){requestAnimationFrame(function(){requestAnimationFrame(r);});})');

  await mouseDragSelect(cdp, 'document.getElementById("anchorWord")');
  const selection = await cdp.eval('window.getSelection().toString()');
  log('  鼠标拖选后原生选区 = ' + JSON.stringify(selection));
  if (selection !== '乙丙') throw new Error('真实鼠标拖拽未能选中「乙丙」，实际=' + JSON.stringify(selection));

  // 独立几何基线（鼠标选择触发 selectionchange 已冻结基线，这里再外部复算）
  const baseTop = await cdp.eval(
    '(function(){var w=document.getElementById("scrollWindow").getBoundingClientRect();' +
    'var p=document.getElementById("anchorParagraph").getBoundingClientRect();return p.top-w.top;})()'
  );

  await cdp.eval('document.getElementById("filterInput").value="典章"; "set"');
  await clickElement(cdp, 'filterButton');
  const rf = await waitReportLabel(cdp, 'filter:典章');
  log('  点击筛选后: selection=' + JSON.stringify(rf.selectionText) +
    ' drift=' + rf.drift.toFixed(3) + 'px removed=' + rf.removedCount +
    ' (' + rf.removedHeight + 'px) pass=' + rf.pass);

  await clickElement(cdp, 'restoreButton');
  const rr = await waitReportLabel(cdp, 'restore');
  log('  点击恢复后: selection=' + JSON.stringify(rr.selectionText) +
    ' drift=' + rr.drift.toFixed(3) + 'px count=' + rr.itemCount + ' pass=' + rr.pass);

  const finalSelection = await cdp.eval('window.getSelection().toString()');
  const externalDrift = await cdp.eval(
    '(function(){var w=document.getElementById("scrollWindow").getBoundingClientRect();' +
    'var p=document.getElementById("anchorParagraph").getBoundingClientRect();' +
    'return (p.top-w.top)-' + JSON.stringify(baseTop) + ';})()'
  );
  log('  外部 rect 复算相对基线位移 = ' + Number(externalDrift).toFixed(3) + 'px；最终选区=' + JSON.stringify(finalSelection));

  const checks = [
    ['鼠标拖选选中乙丙', selection === '乙丙'],
    ['筛选后选区=乙丙', rf.selectionText === '乙丙'],
    ['筛选后属原段落', rf.anchorSameParagraph === true],
    ['筛选后 |drift|<=1', Math.abs(rf.drift) <= 1],
    ['移除批次 10 条/300px', rf.removedCount === 10 && rf.removedHeight === 300],
    ['恢复后选区=乙丙', rr.selectionText === '乙丙'],
    ['恢复后属原段落', rr.anchorSameParagraph === true],
    ['恢复后 |drift|<=1', Math.abs(rr.drift) <= 1],
    ['恢复后 121 条', rr.itemCount === 121],
    ['最终选区=乙丙', finalSelection === '乙丙'],
    ['外部复算 |位移|<=1', Math.abs(Number(externalDrift)) <= 1]
  ];
  let ok = true;
  for (const [name, passed] of checks) {
    log('  ' + (passed ? 'PASS ' : 'FAIL ') + name);
    if (!passed) ok = false;
  }
  return { ok, checks };
}

async function phaseSampleHook(cdp, baseUrl) {
  log('\n=== C. URL 钩子 index.html?sample=1（无交互自动样例）===');
  await cdp.send('Page.navigate', { url: baseUrl + 'index.html?sample=1' });
  const raw = await cdp.poll('window.__SAMPLE_REPORT__ ? JSON.stringify(window.__SAMPLE_REPORT__) : ""',
    { timeout: 30000, label: 'sample=1 报告' });
  const rep = JSON.parse(raw);
  log('  sample 汇总 pass=' + rep.pass +
    ' filter.drift=' + (rep.filter && rep.filter.drift != null ? rep.filter.drift.toFixed(3) : '?') +
    ' restore.drift=' + (rep.restore && rep.restore.drift != null ? rep.restore.drift.toFixed(3) : '?') +
    ' selection=' + JSON.stringify(rep.finalSelection));
  const banner = await cdp.eval('document.getElementById("sampleBanner").getAttribute("data-result")');
  log('  横幅 data-result=' + banner);
  const ok = rep.pass === true && banner === 'passed' &&
    Math.abs(rep.filter.drift) <= 1 && Math.abs(rep.restore.drift) <= 1 &&
    rep.finalSelection === '乙丙';
  log('  ' + (ok ? 'PASS ' : 'FAIL ') + 'URL 钩子公开样例契约');
  return { ok, rep, banner };
}

/* ---------------- 主流程 ---------------- */

async function main() {
  const server = await startStaticServer();
  const port = server.address().port;
  const baseUrl = 'http://127.0.0.1:' + port + '/';
  log('静态服务已启动: ' + baseUrl + '（根目录 ' + ROOT + '）');

  const bin = findBrowser();
  if (!bin) {
    log('未找到本机 Chrome/Chromium。请安装 Chrome，或设置 CHROME_BIN 环境变量后重试；');
    log('也可以直接启动静态服务并在浏览器打开 tests/tests.html 查看同一套测试。');
    server.close();
    process.exit(3);
  }
  log('使用浏览器: ' + bin);

  const chrome = launchChrome(bin);
  let cdp = null;
  let exitCode = 0;
  try {
    const devtoolsWs = await Promise.race([
      chrome.waiter.promise,
      sleep(15000).then(() => { throw new Error('Chrome DevTools 端点等待超时'); })
    ]);
    const { wsUrl } = await getPageWsUrl(devtoolsWs);
    cdp = new CDP(wsUrl);
    await cdp.connect();

    const suite = await phaseSuite(cdp, baseUrl);
    const mouse = await phaseMouseFlow(cdp, baseUrl);
    const hook = await phaseSampleHook(cdp, baseUrl);

    log('\n================ 核验总结 ================');
    const suiteOk = suite.report.failed === 0 && suite.report.total > 0 &&
      suite.iframeErrList.length === 0;
    log('A 浏览器套件: ' + (suiteOk ? '通过' : '失败') +
      '（' + suite.report.passed + '/' + suite.report.total + '）' +
      (suite.iframeErrList.length ? '；iframe 错误 ' + suite.iframeErrList.length : ''));
    log('B 真实鼠标路径: ' + (mouse.ok ? '通过' : '失败'));
    log('C URL 样例钩子: ' + (hook.ok ? '通过' : '失败'));

    if (suite.consoleIssues.length) {
      log('注：捕获到控制台 warning/error（不必然代表失败）：');
      suite.consoleIssues.slice(0, 10).forEach((i) => log('  · ' + i));
    }

    if (suiteOk && mouse.ok && hook.ok) {
      log('\nVERIFICATION OK：公开样例与全部边界用例在真实 Chrome 中通过。');
    } else {
      log('\nVERIFICATION FAILED：请查看上方 FAIL 项与 tests/tests.html 的详细报告。');
      exitCode = 1;
    }
  } catch (err) {
    log('\n运行器异常: ' + (err && err.stack || err));
    exitCode = 1;
  } finally {
    if (cdp) cdp.close();
    chrome.cleanup();
    server.close();
    setTimeout(() => process.exit(exitCode), 200);
  }
}

main().catch((err) => { console.error(err); process.exit(1); });
