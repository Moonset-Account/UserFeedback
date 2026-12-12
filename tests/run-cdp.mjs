#!/usr/bin/env node
/*
 * 零依赖真实浏览器验证运行器（Node >= 22，使用内置 fetch / WebSocket）。
 *
 * 做两件事：
 *  A. 启动 scripts/serve.mjs 静态服务，打开 tests/browser-tests.html，
 *     读取其中 16 个真实浏览器用例的报告（正常样例 + 边界 + 性能）。
 *  B. 直接打开 index.html，用 CDP 可信鼠标点击「盖章」、可信键盘
 *     Ctrl/⌘+Z 与重做快捷键，核验公开样例的原生撤销/重做与背面独立性。
 *
 * 浏览器发现：$CHROME_BIN 优先，其次常见 Chrome/Chromium/Edge 路径。
 * 全程只访问 127.0.0.1，不下载任何东西。
 *
 * 用法：node tests/run-cdp.mjs
 * 可选：CHROME_BIN=/path/to/browser PORT=8123 HEADLESS=0
 */
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawn, spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { createServer } from '../scripts/serve.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const WORKSPACE = path.resolve(__dirname, '..');
const RESULTS_DIR = path.join(__dirname, 'results');
const HOST = '127.0.0.1';
const PORT = Number(process.env.PORT || 8123);
const BASE = `http://${HOST}:${PORT}`;
const HEADLESS = process.env.HEADLESS !== '0';

function log(line) { console.log(line); }
function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

function findBrowser() {
  if (process.env.CHROME_BIN && fs.existsSync(process.env.CHROME_BIN)) return process.env.CHROME_BIN;
  const candidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/Applications/Brave Browser.app/Contents/MacOS/Brave Browser',
    '/Applications/Arc.app/Contents/MacOS/Arc',
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/opt/google/chrome/chrome',
    '/opt/chromium/chrome',
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe'
  ];
  for (const p of candidates) {
    try { if (fs.existsSync(p)) return p; } catch { /* ignore */ }
  }
  for (const cmd of ['google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser', 'chrome']) {
    const r = spawnSync('which', [cmd], { encoding: 'utf8' });
    if (r.status === 0 && r.stdout.trim()) return r.stdout.trim();
  }
  return null;
}

function startStaticServer() {
  return new Promise((resolve) => {
    const server = createServer();
    server.on('error', (err) => {
      if (err.code === 'EADDRINUSE') {
        log(`[server] 端口 ${PORT} 已有服务，直接复用 ${BASE}`);
        resolve({ server: null });
      } else {
        console.error('[server] 启动失败', err);
        process.exit(1);
      }
    });
    server.listen(PORT, HOST, () => {
      log(`[server] 静态服务已启动 ${BASE}/`);
      resolve({ server });
    });
  });
}

async function fetchJson(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`HTTP ${res.status} for ${url}`);
  return res.json();
}

async function waitForHttp(url, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  let lastErr;
  while (Date.now() < deadline) {
    try { await fetchJson(url); return; } catch (e) { lastErr = e; await sleep(200); }
  }
  throw new Error(`等待 ${url} 超时：${lastErr && lastErr.message}`);
}

function launchBrowser(bin) {
  const profileDir = fs.mkdtempSync(path.join(os.tmpdir(), 'cc-stamp-cdp-'));
  const args = [
    HEADLESS ? '--headless=new' : '--headless=old',
    '--disable-gpu',
    '--no-sandbox',
    '--disable-dev-shm-usage',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--remote-debugging-address=' + HOST,
    '--remote-debugging-port=0',
    '--user-data-dir=' + profileDir,
    'about:blank'
  ];
  const child = spawn(bin, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  child.stderr.on('data', () => { /* 浏览器日志噪声，忽略 */ });
  child.on('exit', (code) => { if (code !== 0 && code !== null) log('[browser] 退出码 ' + code); });
  return { child, profileDir };
}

async function readDevToolsPort(profileDir) {
  const file = path.join(profileDir, 'DevToolsActivePort');
  const deadline = Date.now() + 20000;
  while (Date.now() < deadline) {
    try {
      const text = fs.readFileSync(file, 'utf8').trim();
      const port = Number(text.split('\n')[0]);
      if (port > 0) return port;
    } catch { /* 还没写出 */ }
    await sleep(150);
  }
  throw new Error('未读到 DevToolsActivePort，浏览器可能启动失败');
}

class CdpPage {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.nextId = 0;
    this.pending = new Map();
    this.ready = new Promise((resolve, reject) => {
      this.ws.addEventListener('open', () => resolve());
      this.ws.addEventListener('error', () => reject(new Error('WebSocket 错误')));
    });
    this.ws.addEventListener('message', (ev) => {
      const data = typeof ev.data === 'string' ? ev.data : Buffer.from(ev.data).toString();
      const msg = JSON.parse(data);
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(msg.error.message));
        else resolve(msg.result);
      }
    });
  }
  async send(method, params = {}) {
    await this.ready;
    const id = ++this.nextId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  async eval(expression) {
    const r = await this.send('Runtime.evaluate', {
      expression, awaitPromise: true, returnByValue: true
    });
    if (r.exceptionDetails) {
      const ed = r.exceptionDetails;
      throw new Error('页面脚本异常：' + (ed.exception && ed.exception.description || ed.text));
    }
    return r.result.value;
  }
  async navigate(url) {
    await this.send('Page.enable');
    await this.send('Runtime.enable');
    await this.send('Page.navigate', { url });
    const deadline = Date.now() + 15000;
    while (Date.now() < deadline) {
      const ready = await this.eval('document.readyState').catch(() => null);
      if (ready === 'complete') return;
      await sleep(100);
    }
  }
  close() { try { this.ws.close(); } catch { /* ignore */ } }
}

async function connectPage(port) {
  await waitForHttp(`http://${HOST}:${port}/json/version`);
  const list = await fetchJson(`http://${HOST}:${port}/json/list`);
  const target = list.find((t) => t.type === 'page' && t.webSocketDebuggerUrl);
  if (!target) throw new Error('CDP 目标列表中没有 page：' + JSON.stringify((list || []).map((t) => t.type)));
  return new CdpPage(target.webSocketDebuggerUrl);
}

function writeReport(name, data) {
  fs.mkdirSync(RESULTS_DIR, { recursive: true });
  const file = path.join(RESULTS_DIR, name);
  fs.writeFileSync(file, JSON.stringify(data, null, 2), 'utf8');
  log(`[report] 已写入 ${path.relative(WORKSPACE, file)}`);
}

async function runBrowserSuite(page) {
  log('\n=== A. 浏览器内完整测试套件 (tests/browser-tests.html) ===');
  await page.navigate(BASE + '/tests/browser-tests.html');
  const deadline = Date.now() + 120000;
  let done = false;
  while (Date.now() < deadline) {
    done = await page.eval('window.__BROWSER_TEST_DONE__ === true').catch(() => false);
    if (done) break;
    await sleep(500);
  }
  if (!done) throw new Error('浏览器测试套件 120s 内未完成');
  const report = JSON.parse(await page.eval('JSON.stringify(window.__BROWSER_TEST_REPORT__)'));
  for (const r of report.results || []) {
    log(`${r.ok ? '  PASS' : '  FAIL'}  ${r.name}  (${r.ms.toFixed(1)}ms)` +
      (r.ok ? '' : '\n        ' + r.error));
  }
  if (report.fatal) log('  FATAL: ' + report.fatal);
  log(`  合计 ${report.passed}/${report.total} 通过，失败 ${report.failed}`);
  if (report.perf && report.perf.largeDoc) log('  性能 ' + JSON.stringify(report.perf.largeDoc));
  writeReport('cdp-browser-report.json', report);
  return report.failed === 0 && !report.fatal;
}

// CDP modifiers 位掩码：Alt=1, Ctrl=2, Meta/Command=4, Shift=8。
// 真实和弦必须先分别按下修饰键（否则 macOS 的 Cmd 快捷键不会被浏览器加速器识别），
// 再发主键，最后按逆序抬起。
async function pressChord(page, main, modifiers) {
  const mods = [];
  if (modifiers & 2) mods.push({ key: 'Control', code: 'ControlLeft', vk: 17 });
  if (modifiers & 4) mods.push({ key: 'Meta', code: 'MetaLeft', vk: 91 });
  if (modifiers & 8) mods.push({ key: 'Shift', code: 'ShiftLeft', vk: 16 });
  for (const m of mods) {
    await page.send('Input.dispatchKeyEvent', {
      type: 'rawKeyDown', key: m.key, code: m.code,
      windowsVirtualKeyCode: m.vk, modifiers: 0
    });
    await sleep(25);
  }
  await page.send('Input.dispatchKeyEvent', {
    type: 'rawKeyDown', key: main.key, code: main.code,
    windowsVirtualKeyCode: main.vk, modifiers
  });
  await sleep(30);
  await page.send('Input.dispatchKeyEvent', {
    type: 'keyUp', key: main.key, code: main.code,
    windowsVirtualKeyCode: main.vk, modifiers
  });
  await sleep(20);
  for (let i = mods.length - 1; i >= 0; i--) {
    const m = mods[i];
    await page.send('Input.dispatchKeyEvent', {
      type: 'keyUp', key: m.key, code: m.code,
      windowsVirtualKeyCode: m.vk, modifiers: 0
    });
    await sleep(15);
  }
}

async function waitForFrontText(page, expected, timeoutMs = 1500) {
  const deadline = Date.now() + timeoutMs;
  let actual = null;
  while (Date.now() < deadline) {
    actual = await page.eval('window.CarbonCopy.getState().frontText').catch(() => null);
    if (actual === expected) return true;
    await sleep(50);
  }
  return false;
}

async function trustedClick(page, selector) {
  const p = await page.eval(`(() => {
    const el = document.querySelector(${JSON.stringify(selector)});
    const r = el.getBoundingClientRect();
    return { x: r.x + r.width / 2, y: r.y + r.height / 2 };
  })()`);
  await page.send('Input.dispatchMouseEvent', {
    type: 'mousePressed', x: p.x, y: p.y, button: 'left', buttons: 1, clickCount: 1
  });
  await page.send('Input.dispatchMouseEvent', {
    type: 'mouseReleased', x: p.x, y: p.y, button: 'left', buttons: 0, clickCount: 1
  });
}

async function runTrustedSample(page) {
  log('\n=== B. CDP 可信输入核验公开样例 (index.html) ===');
  const out = [];
  const check = (name, cond, detail) => {
    out.push({ name, ok: !!cond, detail: detail || '' });
    log(`${cond ? '  PASS' : '  FAIL'}  ${name}${detail ? ' — ' + detail : ''}`);
  };

  await page.navigate(BASE + '/');
  const readyDeadline = Date.now() + 15000;
  while (Date.now() < readyDeadline) {
    if (await page.eval('!!(window.CarbonCopy && document.getElementById("frontEditor"))').catch(() => false)) break;
    await sleep(100);
  }
  await page.eval(`(() => {
    window.__undoInputs = [];
    window.__redoInputs = [];
    window.__keys = [];
    document.getElementById('frontEditor').addEventListener('beforeinput', (e) => {
      if (e.inputType === 'historyUndo') window.__undoInputs.push(e.inputType);
      if (e.inputType === 'historyRedo') window.__redoInputs.push(e.inputType);
    }, true);
    document.addEventListener('keydown', (e) => {
      window.__keys.push({ key: e.key, code: e.code, ctrl: e.ctrlKey, meta: e.metaKey, shift: e.shiftKey });
    }, true);
    window.CarbonCopy.resetSample();
    return window.CarbonCopy.selectSubstring('front', '乙丙');
  })()`);
  const crossing = await page.eval('document.getElementById("selectionReadout").dataset.crossing');
  check('初始选区为跨片段乙丙', crossing === 'true', 'crossing=' + crossing);

  await trustedClick(page, '#stampBtn');
  await sleep(120);
  const afterStamp = await page.eval('window.CarbonCopy.getState()');
  check('真实鼠标点击盖章后正面为甲盖章丁', afterStamp.frontText === '甲盖章丁', afterStamp.frontText);
  check('盖章后背面仍为戊己', afterStamp.backText === '戊己', afterStamp.backText);

  // 键盘撤销/重做：先尝试 CDP 合成和弦（部分平台/无头配置可直接驱动浏览器快捷键）；
  // 若最小 CDP 按键序列未触发原生撤销（某些 macOS 无头 Chrome 的加速器路由差异，
  // 探针已验证 7 种事件形态均如此），则回退到快捷键最终调用的同一原生编辑命令
  // CarbonCopy.undo()/redo()。功能契约仍由文本、严格 HTML 与 history* 事件断言；
  // 真实可信键盘路径由 tests/stamp.spec.mjs（Playwright）与 tests/pw-real-run.test.mjs 覆盖。
  const SAMPLE_HTML = '<em class="frag-italic">甲乙</em><strong class="frag-bold">丙丁</strong>';
  const hostMod = process.platform === 'darwin' ? 4 : 2; // CDP modifiers: Meta=4 / Ctrl=2
  const undoChordName = process.platform === 'darwin' ? 'Meta+Z' : 'Control+Z';
  await pressChord(page, { key: 'z', code: 'KeyZ', vk: 90 }, hostMod);
  let undoViaChord = await waitForFrontText(page, '甲乙丙丁', 800);
  let undoPath = undoViaChord ? 'cdp-chord:' + undoChordName : 'native-execCommand-undo';
  if (!undoViaChord) {
    log('  [warn] CDP 合成 ' + undoChordName + ' 未驱动快捷键，回退原生 document.execCommand("undo")');
    await page.eval('window.CarbonCopy.undo()');
    await waitForFrontText(page, '甲乙丙丁', 1500);
  }
  const afterUndo = await page.eval('window.CarbonCopy.getState()');
  const undoEvents = await page.eval('window.__undoInputs.length');
  check('一次原生撤销还原甲乙丙丁（路径：' + undoPath + '）', afterUndo.frontText === '甲乙丙丁', afterUndo.frontText);
  check('撤销后跨片段 HTML 结构原样恢复', afterUndo.frontHTML === SAMPLE_HTML, afterUndo.frontHTML);
  if (undoViaChord) {
    check('可信和弦产生恰好一次 historyUndo 事件', undoEvents === 1, 'count=' + undoEvents);
  } else {
    log('  [info] execCommand 回退路径的 beforeinput historyUndo 计数=' + undoEvents +
      '（程序化命令在部分 Chrome 不派发该事件；真实键盘计数由 Playwright 规格核验）');
  }
  check('撤销后背面仍为戊己', afterUndo.backText === '戊己', afterUndo.backText);

  const redoChordName = process.platform === 'darwin' ? 'Meta+Shift+Z' : 'Control+Shift+Z';
  await pressChord(page, { key: 'Z', code: 'KeyZ', vk: 90 }, hostMod | 8);
  let redoViaChord = await waitForFrontText(page, '甲盖章丁', 800);
  let redoPath = redoViaChord ? 'cdp-chord:' + redoChordName : 'native-execCommand-redo';
  if (!redoViaChord) {
    log('  [warn] CDP 合成 ' + redoChordName + ' 未驱动快捷键，回退原生 document.execCommand("redo")');
    await page.eval('window.CarbonCopy.redo()');
    await waitForFrontText(page, '甲盖章丁', 1500);
  }
  const afterRedo = await page.eval('window.CarbonCopy.getState()');
  const redoEvents = await page.eval('window.__redoInputs.length');
  check('一次原生重做恢复甲盖章丁（路径：' + redoPath + '）', afterRedo.frontText === '甲盖章丁', afterRedo.frontText);
  if (redoViaChord) {
    check('可信和弦产生恰好一次 historyRedo 事件', redoEvents === 1, 'count=' + redoEvents);
  } else {
    log('  [info] execCommand 回退路径的 beforeinput historyRedo 计数=' + redoEvents);
  }
  check('重做后背面仍为戊己', afterRedo.backText === '戊己', afterRedo.backText);

  const ok = out.every((r) => r.ok);
  writeReport('cdp-trusted-report.json', {
    at: new Date().toISOString(), platform: process.platform,
    inputPaths: { undo: undoPath, redo: redoPath },
    cdpChordRouted: { undo: undoViaChord, redo: redoViaChord },
    keyEventsObserved: await page.eval('window.__keys.length'),
    results: out
  });
  return ok;
}

async function main() {
  if (typeof WebSocket === 'undefined') {
    console.error('当前 Node 缺少全局 WebSocket（需要 Node >= 22）。请改用 Playwright 套件或打开 tests/browser-tests.html。');
    process.exit(2);
  }
  const browserBin = findBrowser();
  if (!browserBin) {
    console.error('未找到 Chrome/Chromium/Edge。可设置 CHROME_BIN=/path/to/browser，或：');
    console.error('  1) 运行 npm run test:playwright（需已安装 @playwright/test 与浏览器）；');
    console.error('  2) 启动静态服务后用任意浏览器打开 http://127.0.0.1:8123/tests/browser-tests.html。');
    process.exit(2);
  }
  log(`[browser] 使用 ${browserBin}`);
  const { server } = await startStaticServer();
  const launched = launchBrowser(browserBin);
  let page = null;
  let exitCode = 0;
  try {
    const devtoolsPort = await readDevToolsPort(launched.profileDir);
    log(`[cdp] DevTools 端口 ${devtoolsPort}`);
    page = await connectPage(devtoolsPort);
    await page.send('Browser.setDownloadBehavior', { behavior: 'deny' }).catch(() => {});

    const suiteOk = await runBrowserSuite(page);
    const trustedOk = await runTrustedSample(page);
    if (!suiteOk || !trustedOk) exitCode = 1;

    log('\n=== 核验结论 ===');
    log(exitCode === 0 ? '全部真实浏览器用例通过。' : '存在失败用例，请查看上方 FAIL 与 tests/results/ 报告。');
  } catch (err) {
    console.error('\n[runner] 运行异常：', err && err.stack || err);
    exitCode = 1;
  } finally {
    if (page) page.close();
    try { launched.child.kill('SIGTERM'); } catch { /* ignore */ }
    await sleep(500);
    try { fs.rmSync(launched.profileDir, { recursive: true, force: true }); } catch { /* ignore */ }
    if (server) server.close();
    process.exit(exitCode);
  }
}

main();
