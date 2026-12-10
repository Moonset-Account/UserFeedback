#!/usr/bin/env node
/**
 * 真实浏览器核验（零第三方依赖），既可直接运行 `node scripts/verify-browser.mjs`，
 * 也可被 tests/cdp-browser.test.mjs 通过 node:test 调用。
 *
 * 流程：
 *   1. 启动 scripts/serve.mjs（仅 127.0.0.1，默认随机端口避免冲突）；
 *   2. 找到本机 Chrome / Chromium / Edge，headless 启动并开启 CDP；
 *   3. 在真实 index.html 上运行 tests/browser-suite.js（12 组用例）；
 *   4. 再打开 tests/browser-tests.html，读取 iframe 内运行的同套结果；
 *   5. 收集页面异常、控制台错误、网络请求（核验无外部目标），截图并写 JSON/MD 报告；
 *   6. 返回结构化结果；CLI 模式下失败退出码 1。
 *
 * 环境变量：CHROME_BIN 指定浏览器；PORT 指定服务端口（默认 0=随机）；HEADLESS=0 显示窗口。
 */
import { spawn, spawnSync } from 'node:child_process';
import {
  mkdirSync, mkdtempSync, writeFileSync, readFileSync, existsSync, rmSync,
} from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const RESULTS_DIR = path.join(ROOT, 'test-results');
mkdirSync(RESULTS_DIR, { recursive: true });

const PORT_ARG = process.env.PORT ?? '0';
const HEADLESS = process.env.HEADLESS !== '0';

function log(...args) { console.log('[verify]', ...args); }

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function fetchJson(url, options) {
  const res = await fetch(url, options);
  if (!res.ok) throw new Error(`HTTP ${res.status} for ${url}`);
  return res.json();
}

/* ---------------- 查找浏览器 ---------------- */
export function findChrome() {
  const candidates = [
    process.env.CHROME_BIN,
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/Applications/Brave Browser.app/Contents/MacOS/Brave Browser',
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/opt/google/chrome/chrome',
  ].filter(Boolean);
  for (const p of candidates) {
    try { if (existsSync(p)) return p; } catch { /* ignore */ }
  }
  for (const name of ['google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser']) {
    const r = spawnSync('which', [name], { encoding: 'utf8' });
    if (r.status === 0 && r.stdout.trim()) return r.stdout.trim();
  }
  return null;
}

/* ---------------- 启动静态服务 ---------------- */
function startServer() {
  return new Promise((resolve, reject) => {
    const server = spawn(process.execPath, [path.join(ROOT, 'scripts', 'serve.mjs'), `--port=${PORT_ARG}`], {
      cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
    });
    let stdout = '';
    const timer = setTimeout(() => reject(new Error('静态服务启动超时')), 10000);
    server.stdout.on('data', (chunk) => {
      stdout += chunk.toString();
      const m = stdout.match(/SERVER_READY (http:\/\/[^\s]+)\//);
      if (m) {
        clearTimeout(timer);
        resolve({ child: server, baseUrl: m[1] });
      }
    });
    server.stderr.on('data', (c) => process.stderr.write('[serve] ' + c));
    server.on('exit', (code) => { clearTimeout(timer); if (code !== 0 && !server.killed) reject(new Error(`静态服务退出 code=${code}`)); });
  });
}

/* ---------------- 极简 CDP 客户端 ---------------- */
class CDP {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.nextId = 0;
    this.pending = new Map();
    this.handlers = new Set();
    this.ready = new Promise((resolve, reject) => {
      this.ws.addEventListener('open', resolve, { once: true });
      this.ws.addEventListener('error', () => reject(new Error('CDP WebSocket 连接失败: ' + wsUrl)), { once: true });
    });
    this.ws.addEventListener('message', (event) => {
      let msg;
      try { msg = JSON.parse(event.data); } catch { return; }
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(`CDP ${msg.method || ''}: ${msg.error.message}`));
        else resolve(msg.result);
      } else if (msg.method) {
        for (const h of this.handlers) { try { h(msg); } catch { /* ignore */ } }
      }
    });
  }
  onEvent(fn) { this.handlers.add(fn); }
  async connect() { await this.ready; }
  send(method, params = {}) {
    const id = ++this.nextId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  async evaluate(expression, { awaitPromise = true } = {}) {
    const r = await this.send('Runtime.evaluate', {
      expression, awaitPromise, returnByValue: true,
    });
    if (r.exceptionDetails) {
      const ed = r.exceptionDetails;
      throw new Error('页面求值异常: ' + (ed.exception?.description || ed.text || JSON.stringify(ed)));
    }
    return r.result?.value;
  }
  close() { try { this.ws.close(); } catch { /* ignore */ } }
}

/* ---------------- 启动 Chrome ---------------- */
async function launchChrome(chromeBin, baseUrl) {
  const userDataDir = mkdtempSync(path.join(os.tmpdir(), 'dte-chrome-'));
  const args = [
    HEADLESS ? '--headless=new' : '--headless=old',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-sync',
    '--disable-default-apps',
    // 避免 headless/后台场景下定时器与 rAF 被节流，保证性能采样与异步包时序稳定
    '--disable-background-timer-throttling',
    '--disable-renderer-backgrounding',
    '--disable-backgrounding-occluded-windows',
    '--disable-features=CalculateNativeWinOcclusion',
    '--remote-debugging-port=0',
    `--user-data-dir=${userDataDir}`,
    '--window-size=1440,900',
    `${baseUrl}/index.html`,
  ];
  if (process.env.CHROME_NO_SANDBOX === '1') args.push('--no-sandbox');
  const chrome = spawn(chromeBin, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  chrome.stderr.on('data', (c) => {
    const text = c.toString();
    if (/DevTools listening|Fatal|ERROR:/i.test(text)) process.stderr.write('[chrome] ' + text);
  });

  const activePortFile = path.join(userDataDir, 'DevToolsActivePort');
  let cdpPort = null;
  for (let i = 0; i < 100; i += 1) {
    if (existsSync(activePortFile)) {
      const lines = readFileSync(activePortFile, 'utf8').trim().split('\n');
      cdpPort = Number(lines[0]);
      if (cdpPort) break;
    }
    if (chrome.exitCode !== null) throw new Error(`Chrome 提前退出 code=${chrome.exitCode}`);
    await sleep(200);
  }
  if (!cdpPort) throw new Error('未能从 DevToolsActivePort 获取 CDP 端口');

  let targets = null;
  for (let i = 0; i < 50; i += 1) {
    try {
      targets = await fetchJson(`http://127.0.0.1:${cdpPort}/json/list`);
      if (Array.isArray(targets) && targets.some((t) => t.type === 'page' && t.webSocketDebuggerUrl)) break;
    } catch { /* retry */ }
    await sleep(200);
  }
  const page = targets.find((t) => t.type === 'page' && t.webSocketDebuggerUrl);
  if (!page) throw new Error('未找到可调试的 page 目标');

  const cdp = new CDP(page.webSocketDebuggerUrl);
  await cdp.connect();
  return { chrome, cdp, cdpPort, userDataDir };
}

async function waitForDTE(cdp, timeoutMs = 20000) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    const ready = await cdp.evaluate(
      `({ rs: document.readyState, dte: !!(window.DTE && window.DTE.input) })`,
      { awaitPromise: false },
    ).catch(() => null);
    if (ready?.rs === 'complete' && ready?.dte) return;
    await sleep(200);
  }
  throw new Error('index.html 的 window.DTE 未就绪');
}

async function waitForTestPageResult(cdp, timeoutMs) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    const value = await cdp.evaluate(`window.__BROWSER_TEST_RESULT__ || null`, { awaitPromise: false }).catch(() => null);
    if (value && typeof value === 'object' && Array.isArray(value.results)) return value;
    await sleep(1000);
  }
  throw new Error('测试页在超时内未产出 window.__BROWSER_TEST_RESULT__');
}

async function screenshot(cdp, name) {
  const { data } = await cdp.send('Page.captureScreenshot', {
    format: 'png',
    captureBeyondViewport: true,
  });
  const file = path.join(RESULTS_DIR, name);
  writeFileSync(file, Buffer.from(data, 'base64'));
  log(`截图已保存 ${path.relative(ROOT, file)}`);
}

function printResult(title, result) {
  const icon = result.ok ? 'PASS' : 'FAIL';
  log(`===== ${title}: ${icon} ${result.passed}/${result.total} =====`);
  for (const r of result.results) {
    console.log(`  ${r.ok ? '✓' : '✕'} ${r.name} (${r.ms}ms)${r.ok && r.detail ? ` — ${r.detail}` : ''}`);
    if (!r.ok) console.log(`      ${String(r.detail).split('\n').slice(0, 8).join('\n      ')}`);
  }
  if (result.perf) log(`性能采样: ${JSON.stringify(result.perf)}`);
  if (result.timing) log(`时序: ${JSON.stringify(result.timing)}`);
}

async function getChromeVersion(port) {
  try {
    const v = await fetchJson(`http://127.0.0.1:${port}/json/version`);
    return v.Browser || 'unknown';
  } catch { return 'unknown'; }
}

function writeMarkdownReport(report, indexResult, testPageResult) {
  const lines = [];
  lines.push('# 浏览器核验报告（由 scripts/verify-browser.mjs 真实运行生成）');
  lines.push('');
  lines.push(`- 生成时间：${report.generatedAt}`);
  lines.push(`- 浏览器：${report.chrome}（${report.chromeVersion}）`);
  lines.push(`- 服务地址：${report.baseUrl}`);
  lines.push(`- 入口页套件：${indexResult.passed}/${indexResult.total} ${indexResult.ok ? '✅ PASS' : '❌ FAIL'}`);
  lines.push(`- 测试页 iframe 套件：${testPageResult.passed}/${testPageResult.total} ${testPageResult.ok ? '✅ PASS' : '❌ FAIL'}`);
  lines.push(`- 未捕获页面异常：${report.pageErrors.length}`);
  lines.push(`- 非 localhost 网络请求：${report.externalRequests.length}`);
  if (report.perf) lines.push(`- 全局帧统计：\`\`\`json\n${JSON.stringify(report.perf, null, 2)}\n\`\`\``);
  if (report.fpsSample) lines.push(`- 播放 1s 窗口帧率采样：\`\`\`json\n${JSON.stringify(report.fpsSample, null, 2)}\n\`\`\``);
  lines.push('');
  lines.push('## 入口页用例明细');
  lines.push('');
  for (const r of indexResult.results) {
    lines.push(`- ${r.ok ? '✅' : '❌'} **${r.name}**（${r.ms}ms）${r.detail ? ` — ${String(r.detail).replace(/\n/g, ' ')}` : ''}`);
  }
  if (report.pageErrors.length) {
    lines.push('');
    lines.push('## 页面异常');
    report.pageErrors.forEach((e) => lines.push(`- ${String(e).slice(0, 500)}`));
  }
  writeFileSync(path.join(RESULTS_DIR, 'verification-report.md'), lines.join('\n') + '\n');
}

/** 运行完整真实浏览器核验；返回结构化结果（不调用 process.exit）。 */
export async function runBrowserVerification() {
  if (typeof WebSocket === 'undefined') {
    return {
      ok: false,
      error: `当前 Node 缺少全局 WebSocket（需要 Node >= 22，当前 ${process.version}）。`
        + '可启动 ./serve.sh 后手动打开 /tests/browser-tests.html。',
    };
  }
  const chromeBin = findChrome();
  if (!chromeBin) {
    return { ok: false, error: '未找到 Chrome/Chromium/Edge；可设置 CHROME_BIN，或手动打开测试页。' };
  }
  log(`浏览器: ${chromeBin}`);

  const server = await startServer();
  log(`静态服务: ${server.baseUrl}/`);
  const baseUrl = server.baseUrl;
  const externalRequests = [];
  const pageErrors = [];
  const consoleErrors = [];
  let session = null;

  try {
    session = await launchChrome(chromeBin, baseUrl);
    const { cdp } = session;
    log('CDP 已连接');

    cdp.onEvent((msg) => {
      if (msg.method === 'Runtime.exceptionThrown') {
        const d = msg.params.exceptionDetails;
        pageErrors.push(d?.exception?.description || d?.text || JSON.stringify(d));
      } else if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') {
        const text = (msg.params.args || []).map((a) => a.description || a.value || '').join(' ');
        if (text) consoleErrors.push(text);
      } else if (msg.method === 'Network.requestWillBeSent') {
        externalRequests.push(msg.params.request.url);
      }
    });
    await cdp.send('Page.enable');
    await cdp.send('Runtime.enable');
    await cdp.send('Network.enable');
    await cdp.send('Log.enable');

    await waitForDTE(cdp);
    await sleep(300);

    log('在 index.html 上运行浏览器套件…');
    const indexResult = await cdp.evaluate(`(async () => {
      const mod = await import('/tests/browser-suite.js');
      return await mod.runBrowserTests(window.DTE, document);
    })()`);
    printResult('index.html 套件', indexResult);
    writeFileSync(path.join(RESULTS_DIR, 'browser-suite-index.json'), JSON.stringify(indexResult, null, 2));
    await screenshot(cdp, 'index-final.png');

    log('导航到 tests/browser-tests.html …');
    await cdp.send('Page.navigate', { url: `${baseUrl}/tests/browser-tests.html` });
    const testPageResult = await waitForTestPageResult(cdp, 120000);
    printResult('browser-tests.html（iframe 入口）', testPageResult);
    writeFileSync(path.join(RESULTS_DIR, 'browser-tests-page.json'), JSON.stringify(testPageResult, null, 2));
    await sleep(500);
    await screenshot(cdp, 'browser-tests.png');

    const allowed = (u) => {
      try {
        const url = new URL(u);
        return (url.hostname === '127.0.0.1' || url.hostname === 'localhost')
          && url.port === String(new URL(baseUrl).port);
      } catch { return false; }
    };
    const external = [...new Set(externalRequests)].filter(
      (u) => !allowed(u) && !u.startsWith('data:') && !u.startsWith('blob:'),
    );
    log(`观察到 ${externalRequests.length} 个页面请求；非本机源: ${external.length ? external.join(', ') : '无'}`);
    writeFileSync(path.join(RESULTS_DIR, 'network-requests.json'), JSON.stringify([...new Set(externalRequests)], null, 2));

    const report = {
      generatedAt: new Date().toISOString(),
      chrome: chromeBin,
      chromeVersion: await getChromeVersion(session.cdpPort),
      baseUrl,
      index: { ok: indexResult.ok, passed: indexResult.passed, total: indexResult.total },
      testPage: { ok: testPageResult.ok, passed: testPageResult.passed, total: testPageResult.total },
      pageErrors,
      consoleErrors: consoleErrors.slice(0, 20),
      externalRequests: external,
      perf: indexResult.perf,
      fpsSample: indexResult.fpsSample,
      timing: indexResult.timing,
    };
    writeFileSync(path.join(RESULTS_DIR, 'browser-verify.json'), JSON.stringify(report, null, 2));
    writeMarkdownReport(report, indexResult, testPageResult);

    const ok = Boolean(indexResult.ok && testPageResult.ok && pageErrors.length === 0 && external.length === 0);
    console.log('\n========== 核验结论 ==========');
    console.log(`功能套件（入口页）: ${indexResult.ok ? 'PASS' : 'FAIL'} ${indexResult.passed}/${indexResult.total}`);
    console.log(`功能套件（测试页）: ${testPageResult.ok ? 'PASS' : 'FAIL'} ${testPageResult.passed}/${testPageResult.total}`);
    console.log(`未捕获页面异常    : ${pageErrors.length === 0 ? 'PASS（0）' : `FAIL（${pageErrors.length}）`}`);
    console.log(`外部网络请求      : ${external.length === 0 ? 'PASS（仅 localhost）' : `FAIL: ${external.join(', ')}`}`);
    if (consoleErrors.length) console.log(`控制台 error（仅供参考）: ${consoleErrors.length} 条`);
    console.log(`报告与截图: ${RESULTS_DIR}`);

    return { ok, indexResult, testPageResult, report };
  } catch (err) {
    console.error('[verify] 运行失败：', err);
    return { ok: false, error: String(err?.stack || err) };
  } finally {
    try { session?.cdp.close(); } catch { /* ignore */ }
    try { session?.chrome.kill('SIGTERM'); } catch { /* ignore */ }
    try { rmSync(session?.userDataDir ?? '', { recursive: true, force: true }); } catch { /* ignore */ }
    try { server.child.kill('SIGTERM'); } catch { /* ignore */ }
  }
}

/* CLI 直接运行 */
const isDirectRun = Boolean(process.argv[1])
  && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isDirectRun) {
  runBrowserVerification().then((r) => process.exit(r.ok ? 0 : 1));
}
