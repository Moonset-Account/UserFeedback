#!/usr/bin/env node
/**
 * scripts/run-browser-tests.mjs
 *
 * 零依赖（仅 Node 内置模块）真实验证器：
 *   1. 在 127.0.0.1 上启动静态服务托管本工作区；
 *   2. 启动本机 Google Chrome / Chromium（headless，CDP）；
 *   3. 打开 tests/tests.html，读取 window.__TEST_REPORT__（正常 + 边界用例）；
 *   4. 打开 index.html，用 CDP Performance.getMetrics 的 LayoutCount
 *      实测“两次高度调整”前后的真实布局次数，断言合计 ≤ 8；
 *   5. 同样实测朴素逐点对照的布局次数作为反模式证据；
 *   6. 写出 tests/test-results.json 并以退出码反映成败。
 *
 * 用法： node scripts/run-browser-tests.mjs
 * 可选： CHROME_BIN=/path/to/chrome node scripts/run-browser-tests.mjs
 *
 * 仅访问 127.0.0.1，不联网、不安装任何依赖、不读取凭据。
 */
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { fileURLToPath } from 'node:url';
import { spawn } from 'node:child_process';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..');
const RESULTS_PATH = path.join(ROOT, 'tests', 'test-results.json');
const LAYOUT_BUDGET = 8;

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon'
};

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function findChrome() {
  if (process.env.CHROME_BIN && fs.existsSync(process.env.CHROME_BIN)) return process.env.CHROME_BIN;
  const candidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser'
  ];
  return candidates.find((p) => fs.existsSync(p)) || null;
}

/** 最小静态文件服务器 */
function startStaticServer() {
  const server = http.createServer((req, res) => {
    try {
      const url = new URL(req.url, 'http://127.0.0.1');
      let rel = decodeURIComponent(url.pathname);
      if (rel === '/') rel = '/index.html';
      const filePath = path.normalize(path.join(ROOT, rel));
      if (!filePath.startsWith(ROOT + path.sep) && filePath !== ROOT) {
        res.writeHead(403); res.end('Forbidden'); return;
      }
      fs.readFile(filePath, (err, data) => {
        if (err) { res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' }); res.end('Not found: ' + rel); return; }
        res.writeHead(200, { 'Content-Type': MIME[path.extname(filePath)] || 'application/octet-stream' });
        res.end(data);
      });
    } catch (e) {
      res.writeHead(500); res.end(String(e));
    }
  });
  return new Promise((resolve, reject) => {
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => resolve(server));
  });
}

/** 极简 CDP 客户端（Node 24 全局 WebSocket） */
class CdpClient {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.nextId = 1;
    this.pending = new Map();
    this.events = [];
    this.consoleErrors = [];
    this.pageErrors = [];
    this.ready = new Promise((resolve, reject) => {
      this.ws.addEventListener('open', () => resolve());
      this.ws.addEventListener('error', (e) => reject(new Error('CDP WebSocket 错误: ' + (e.message || e.type || 'unknown'))));
    });
    this.ws.addEventListener('message', (ev) => {
      let msg;
      try { msg = JSON.parse(typeof ev.data === 'string' ? ev.data : Buffer.from(ev.data).toString()); }
      catch { return; }
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error('CDP ' + msg.method + ' 失败: ' + JSON.stringify(msg.error)));
        else resolve(msg.result);
      } else if (msg.method) {
        this.events.push(msg);
        if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') {
          const text = (msg.params.args || []).map((a) => a.value ?? a.description ?? a.type).join(' ');
          this.consoleErrors.push(text);
        }
        if (msg.method === 'Runtime.exceptionThrown') {
          const d = msg.params.exceptionDetails;
          this.pageErrors.push(d && d.exception ? (d.exception.description || d.text) : String(d));
        }
      }
    });
  }
  send(method, params = {}) {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  async eval(expression, { awaitPromise = true, timeoutMs = 20000 } = {}) {
    const result = await this.send('Runtime.evaluate', {
      expression, returnByValue: true, awaitPromise
    });
    if (result.exceptionDetails) {
      const d = result.exceptionDetails;
      throw new Error('页面脚本异常: ' + (d.exception && d.exception.description || d.text));
    }
    return result.result.value;
  }
  async waitFor(expression, { timeoutMs = 20000, intervalMs = 100 } = {}) {
    const deadline = Date.now() + timeoutMs;
    let last;
    while (Date.now() < deadline) {
      try {
        last = await this.eval(expression, { awaitPromise: false });
      } catch {
        // 导航瞬间默认执行上下文可能尚未就绪，下一轮重试
        last = undefined;
      }
      if (last) return last;
      await sleep(intervalMs);
    }
    throw new Error('等待页面条件超时: ' + expression + '（最后值 ' + JSON.stringify(last) + '）');
  }
  close() { try { this.ws.close(); } catch { /* ignore */ } }
}

async function getJson(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error('HTTP ' + res.status + ' for ' + url);
  return res.json();
}

async function launchChrome(chromeBin, profileDir) {
  const args = [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-sync',
    '--metrics-recording-only',
    '--user-data-dir=' + profileDir,
    '--remote-debugging-port=0',
    '--window-size=1360,940',
    'about:blank'
  ];
  const chrome = spawn(chromeBin, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  let stderrTail = '';
  let chromeExited = null;
  chrome.stderr.on('data', (d) => { stderrTail = (stderrTail + d.toString()).slice(-4000); });
  chrome.stdout.on('data', () => { /* ignore */ });
  chrome.on('exit', (code, signal) => { chromeExited = { code, signal }; });

  const portFile = path.join(profileDir, 'DevToolsActivePort');
  const deadline = Date.now() + 15000;
  let debugPort = null;
  while (Date.now() < deadline) {
    try {
      const txt = fs.readFileSync(portFile, 'utf8');
      debugPort = Number(txt.split('\n')[0].trim());
      if (debugPort) break;
    } catch { /* 还没写出 */ }
    if (chromeExited) throw new Error('Chrome 提前退出: ' + JSON.stringify(chromeExited) + '\n' + stderrTail);
    await sleep(120);
  }
  if (!debugPort) {
    try { chrome.kill('SIGKILL'); } catch { /* ignore */ }
    throw new Error('未能读取 DevToolsActivePort\n' + stderrTail);
  }

  const version = await getJson('http://127.0.0.1:' + debugPort + '/json/version');
  let targets = [];
  for (let i = 0; i < 30; i++) {
    targets = await getJson('http://127.0.0.1:' + debugPort + '/json/list');
    if (targets.some((t) => t.type === 'page' && t.webSocketDebuggerUrl)) break;
    await sleep(120);
  }
  const pageTarget = targets.find((t) => t.type === 'page' && t.webSocketDebuggerUrl);
  if (!pageTarget) throw new Error('未找到 page 目标\n' + JSON.stringify(targets, null, 2));
  return { chrome, debugPort, wsUrl: pageTarget.webSocketDebuggerUrl, version, stderrTail: () => stderrTail };
}

async function layoutCount(cdp) {
  const m = await cdp.send('Performance.getMetrics');
  const hit = (m.metrics || []).find((x) => x.name === 'LayoutCount');
  return hit ? hit.value : null;
}

async function main() {
  const startedAt = new Date().toISOString();
  const server = await startStaticServer();
  const base = 'http://127.0.0.1:' + server.address().port;
  const chromeBin = findChrome();
  if (!chromeBin) {
    console.error('未找到 Chrome/Chromium；可设置 CHROME_BIN 环境变量指定可执行文件路径。');
    server.close();
    process.exit(2);
  }
  const profileDir = fs.mkdtempSync(path.join(os.tmpdir(), 'popover-lab-cdp-'));
  let chromeProc = null;
  let cdp = null;
  const result = {
    startedAt,
    baseUrl: base,
    chromeBin,
    chromeVersion: null,
    tests: null,
    budget: null,
    naive: null,
    consoleErrors: [],
    pageErrors: [],
    ok: false
  };

  try {
    console.log('▶ 静态服务: ' + base + '  (root=' + ROOT + ')');
    console.log('▶ 启动浏览器: ' + chromeBin);
    const launched = await launchChrome(chromeBin, profileDir);
    chromeProc = launched.chrome;
    result.chromeVersion = launched.version.Browser || null;
    console.log('▶ 浏览器: ' + result.chromeVersion);

    cdp = new CdpClient(launched.wsUrl);
    await cdp.ready;
    await cdp.send('Page.enable');
    await cdp.send('Runtime.enable');
    await cdp.send('Performance.enable');
    await cdp.send('Emulation.setDeviceMetricsOverride', {
      width: 1360, height: 940, deviceScaleFactor: 1, mobile: false
    });

    /* ---------- 1) 测试页 ---------- */
    console.log('\n=== 1/3 运行 tests/tests.html 测试套件 ===');
    await cdp.send('Page.navigate', { url: base + '/tests/tests.html' });
    await cdp.waitFor('window.__TEST_REPORT__ && window.__TEST_REPORT__.finishedAt', { timeoutMs: 20000 });
    const report = await cdp.eval('window.__TEST_REPORT__');
    result.tests = {
      total: report.total, passed: report.passed, failed: report.failed, ok: report.ok,
      cases: report.cases, integration: report.integration, fatal: report.fatal || null
    };
    console.log('用例: ' + report.passed + '/' + report.total + ' 通过');
    report.cases.filter((c) => !c.ok).forEach((c) => {
      console.log('  ✗ [' + c.suite + '] ' + c.name + '\n    ' + c.error);
    });
    (report.integration || []).forEach((r) => {
      console.log('  集成 ' + r.label + ': 最大顶边误差 ' + r.maxAbsError + 'px, 失败项 ' + r.failureCount +
        ', 分支 下' + r.counts.below + '/上' + r.counts.above + '/钳' + r.counts.clamped);
    });
    if (report.fatal) console.log('  套件致命异常: ' + report.fatal);

    /* ---------- 2) index.html 两次调整的真实布局预算 ---------- */
    console.log('\n=== 2/3 index.html 两次高度调整 · CDP LayoutCount 预算核验（≤' + LAYOUT_BUDGET + '）===');
    await cdp.send('Page.navigate', { url: base + '/index.html?cdp-probe=1' });
    await cdp.waitFor('window.__labReady === true && window.__lab && window.__lab.lastReport', { timeoutMs: 20000 });
    await sleep(600); // 等待首屏布局/帧稳定

    const m0 = await layoutCount(cdp);
    await cdp.eval("document.getElementById('btn-h1').click(); 'clicked-h1'", { awaitPromise: false });
    await sleep(300); // 让报告面板 DOM 写入后的帧布局也计入（保守口径）
    const m1 = await layoutCount(cdp);
    const h1Report = await cdp.eval('window.__lab.reports[window.__lab.reports.length-1]');

    await cdp.eval("document.getElementById('btn-h2').click(); 'clicked-h2'", { awaitPromise: false });
    await sleep(300);
    const m2 = await layoutCount(cdp);
    const h2Report = await cdp.eval('window.__lab.reports[window.__lab.reports.length-1]');

    const d1 = m1 - m0;
    const d2 = m2 - m1;
    const total = d1 + d2;
    const summarizeReport = (r) => ({
      height: r.height,
      total: r.verification.total,
      passed: r.verification.passed,
      allOk: r.verification.allOk,
      maxAbsError: r.verification.maxAbsError,
      counts: r.plan.counts,
      maxRowError: Math.max.apply(null, r.verification.rows.map((x) => x.absError))
    });
    result.budget = {
      metric: 'CDP Performance.getMetrics LayoutCount',
      baselineLayoutCount: m0,
      afterAdjust1: m1,
      afterAdjust2: m2,
      layoutsAdjust1: d1,
      layoutsAdjust2: d2,
      totalLayoutsTwoAdjustments: total,
      budget: LAYOUT_BUDGET,
      withinBudget: total <= LAYOUT_BUDGET,
      adjust1: summarizeReport(h1Report),
      adjust2: summarizeReport(h2Report)
    };
    console.log('LayoutCount: 基线 ' + m0 + ' → ①后 ' + m1 + '（+' + d1 + '）→ ②后 ' + m2 + '（+' + d2 + '）');
    console.log('两次定位合计真实布局: ' + total + '（预算 ≤ ' + LAYOUT_BUDGET + '）→ ' +
      (total <= LAYOUT_BUDGET ? 'PASS' : 'FAIL'));
    [['① 520', result.budget.adjust1], ['② 200', result.budget.adjust2]].forEach(([label, r]) => {
      console.log('  调整' + label + ': ' + r.passed + '/' + r.total + ' 顶边达标, 最大误差 ' +
        r.maxAbsError + 'px, 分支 下' + r.counts.below + '/上' + r.counts.above + '/钳' + r.counts.clamped);
    });

    /* ---------- 3) 朴素对照的真实布局次数 ---------- */
    console.log('\n=== 3/3 朴素“读一个写一个”对照 · 真实布局计数 ===');
    await cdp.eval('window.__lab.restoreBatched(640)', { awaitPromise: false });
    await sleep(200);
    const n0 = await layoutCount(cdp);
    await cdp.eval('window.__lab.runNaiveTwoPasses(520, 200)', { awaitPromise: true });
    await sleep(300);
    const n1 = await layoutCount(cdp);
    const naiveTotal = n1 - n0;
    result.naive = {
      baselineLayoutCount: n0, afterNaiveTwoPasses: n1,
      naiveLayoutsTwoPasses: naiveTotal,
      note: '朴素逐点交错读写造成 layout thrashing；数值为本次本机 Chrome 实测，题面同场景量级为 43 次'
    };
    console.log('朴素两轮（520→200）真实布局: +' + naiveTotal + ' 次（批量方案同期为 ' + total + ' 次）');
    await cdp.eval('window.__lab.restoreBatched(200)', { awaitPromise: false });

    result.consoleErrors = Array.from(new Set(cdp.consoleErrors));
    result.pageErrors = Array.from(new Set(cdp.pageErrors));
    if (result.consoleErrors.length) console.log('\n控制台 error:\n  ' + result.consoleErrors.join('\n  '));
    if (result.pageErrors.length) console.log('\n页面异常:\n  ' + result.pageErrors.join('\n  '));

    result.ok = report.ok &&
      result.budget.withinBudget &&
      result.budget.adjust1.allOk && result.budget.adjust2.allOk &&
      result.budget.adjust1.maxRowError <= 1 && result.budget.adjust2.maxRowError <= 1 &&
      result.pageErrors.length === 0;

    console.log('\n' + (result.ok ? '✅ 全部核验通过' : '❌ 存在未通过项'));
  } catch (e) {
    result.ok = false;
    result.runnerError = String(e && e.stack || e);
    console.error('\n验证器执行出错: ' + result.runnerError);
  } finally {
    result.finishedAt = new Date().toISOString();
    try { fs.writeFileSync(RESULTS_PATH, JSON.stringify(result, null, 2)); }
    catch (e) { console.error('写结果文件失败: ' + e.message); }
    console.log('结果已写入: ' + path.relative(ROOT, RESULTS_PATH));
    if (cdp) cdp.close();
    if (chromeProc) { try { chromeProc.kill('SIGTERM'); } catch { /* ignore */ } }
    server.close();
    setTimeout(() => process.exit(result.ok ? 0 : 1), 300);
  }
}

main();
