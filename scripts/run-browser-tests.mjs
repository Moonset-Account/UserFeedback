#!/usr/bin/env node
/**
 * run-browser-tests.mjs —— 启动本机 Chrome/Chromium 无头模式，通过 CDP（Node 内置 WebSocket）
 * 打开 /tests/browser.html，等待 window.__BROWSER_TEST_RESULT__ 并打印逐条结果。
 *
 * 用法：node scripts/run-browser-tests.mjs   （或 npm run test:browser）
 * 仅访问 127.0.0.1 上由本脚本启动的静态服务；不联网、不读取凭据。
 * 可用 CHROME_BIN 环境变量指定浏览器可执行文件。
 */

import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import net from 'node:net';
import { createStaticServer, DEFAULT_ROOT } from './serve.mjs';

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function findChrome() {
  if (process.env.CHROME_BIN && fs.existsSync(process.env.CHROME_BIN)) return process.env.CHROME_BIN;
  const candidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/opt/google/chrome/chrome',
  ];
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) return candidate;
  }
  return null;
}

function getFreePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
    server.on('error', reject);
  });
}

async function getJson(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`GET ${url} -> HTTP ${response.status}`);
  return response.json();
}

async function pollEvaluate(cdp, expression, { timeoutMs = 60000, intervalMs = 400, label = 'expression' } = {}) {
  const deadline = Date.now() + timeoutMs;
  let lastValue;
  while (Date.now() < deadline) {
    try {
      lastValue = await cdp.evaluate(expression);
    } catch {
      // 导航瞬间可能出现执行上下文销毁，下一轮重试。
      lastValue = null;
    }
    if (lastValue && lastValue !== 'null' && lastValue !== 'undefined') return lastValue;
    await sleep(intervalMs);
  }
  throw new Error(`等待超时：${label}（最后值=${String(lastValue)}）`);
}

/** 打开应用入口 index.html，核验自动运行的计量与“顺序一致性核验”按钮的真实行为。 */
async function verifyEntryPage(cdp, base) {
  const checks = [];
  await cdp.send('Page.navigate', { url: `${base}/index.html` });

  await pollEvaluate(
    cdp,
    `document.body && document.body.dataset.appReady ? document.body.dataset.appReady : null`,
    { label: 'index 自动运行完成', timeoutMs: 45000 },
  );

  const snapshot = JSON.parse(await cdp.evaluate(`JSON.stringify({
    ready: document.body.dataset.appReady,
    mode: document.getElementById('reader-mode')?.value,
    reads: document.getElementById('metric-reads')?.textContent?.trim(),
    bytes: document.getElementById('metric-bytes')?.textContent?.trim(),
    covered: document.getElementById('metric-covered')?.textContent?.trim(),
    naive: document.getElementById('metric-naive')?.textContent?.trim(),
    budgetStatus: document.getElementById('budget-badge')?.dataset.status,
    budgetText: document.getElementById('budget-badge')?.textContent?.trim(),
    clipRows: document.querySelectorAll('#clip-table-body tr[data-seq]').length,
    logRows: document.querySelectorAll('#request-log-body tr').length,
    logTotal: document.querySelector('#request-log-body tr:last-child td:last-child strong')?.textContent?.trim(),
    timelineBlocks: document.querySelectorAll('#timeline-full .cluster-block').length,
    clusterRows: document.querySelectorAll('#cluster-rows .cluster-row').length,
    windowBars: document.querySelectorAll('#cluster-rows .window-bar').length,
  })`));

  const expectEq = (actual, expected, label) => {
    if (actual !== expected) throw new Error(`入口核验失败：${label} 期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`);
    checks.push(`${label}=${JSON.stringify(actual)}`);
  };
  expectEq(snapshot.ready, 'true', 'appReady');
  expectEq(snapshot.mode, 'http', '默认通道');
  expectEq(snapshot.reads, '4', '读取次数');
  expectEq(snapshot.bytes, '4,224', '传输字节');
  expectEq(snapshot.covered, '4,224', '覆盖预算');
  expectEq(snapshot.naive, '12,288', '朴素字节');
  expectEq(snapshot.budgetStatus, 'passed', '预算判定');
  expectEq(snapshot.clipRows, 32, '片段行数');
  expectEq(snapshot.timelineBlocks, 4, '时间线簇块');
  expectEq(snapshot.clusterRows, 4, '簇明细行');
  expectEq(snapshot.windowBars, 32, '窗口条数');
  if (!(snapshot.logRows >= 5)) throw new Error(`请求日志行数异常：${snapshot.logRows}`);
  if (!snapshot.logTotal || !snapshot.logTotal.includes('4,224')) {
    throw new Error(`请求日志合计异常：${snapshot.logTotal}`);
  }
  checks.push(`请求日志 ${snapshot.logRows} 行，合计 ${snapshot.logTotal}`);

  // 点击“顺序一致性核验”，等待三轮（正/倒/打乱）全部完成。
  await cdp.evaluate(`document.getElementById('btn-consistency').click()`);
  await pollEvaluate(
    cdp,
    `document.body.dataset.consistency ? document.body.dataset.consistency : null`,
    { label: '顺序一致性核验', timeoutMs: 90000 },
  );
  const consistency = JSON.parse(await cdp.evaluate(`JSON.stringify({
    status: document.getElementById('consistency-summary')?.dataset.status,
    text: document.getElementById('consistency-summary')?.textContent?.trim(),
    orderRows: document.querySelectorAll('#order-stats-body tr').length,
    passCells: document.querySelectorAll('#order-stats-body td.status-ok').length,
  })`));
  expectEq(consistency.status, 'passed', '一致性摘要状态');
  expectEq(consistency.orderRows, 3, '顺序统计表行数');
  if (consistency.passCells < 3) throw new Error(`一致性通过单元格不足：${consistency.passCells}`);
  if (!/32\/32/.test(consistency.text)) throw new Error(`一致性文案缺少 32/32：${consistency.text}`);
  checks.push('顺序一致性按钮：正/倒/打乱 3 轮 × 32 片段一致');

  // 截图写入工作区 verification/（真实渲染产物，便于目视核验；可随时删除/重新生成）。
  try {
    const shotDir = path.join(DEFAULT_ROOT, 'verification');
    fs.mkdirSync(shotDir, { recursive: true });
    const capture = async (name, scrollSelector) => {
      if (scrollSelector) {
        await cdp.evaluate(
          `document.querySelector(${JSON.stringify(scrollSelector)})?.scrollIntoView({block:'start'}); 'scrolled'`,
        );
        await sleep(300);
      }
      const shot = await cdp.send('Page.captureScreenshot', { format: 'png' });
      const shotPath = path.join(shotDir, name);
      fs.writeFileSync(shotPath, Buffer.from(shot.data, 'base64'));
      console.log(`[entry-page] 截图：${shotPath}`);
    };
    await capture('entry-1-top.png', null);
    await capture('entry-2-metrics.png', '.metrics');
    await capture('entry-3-clusters.png', '#cluster-rows');
    await capture('entry-4-table.png', '#clip-table-body');
    const full = await cdp.send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true });
    fs.writeFileSync(path.join(shotDir, 'entry-page.png'), Buffer.from(full.data, 'base64'));
    console.log(`[entry-page] 全页截图：${path.join(shotDir, 'entry-page.png')}`);
  } catch (err) {
    console.warn('[entry-page] 截图失败（不影响测试结论）：', err.message);
  }

  console.log('[entry-page] index.html 入口冒烟全部通过：');
  for (const c of checks) console.log(`         · ${c}`);
  console.log('ENTRY_PAGE_OK');
}

/** 极小 CDP 客户端：只实现本脚本需要的 send/evaluate 与事件收集。 */
class CdpClient {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.nextId = 1;
    this.pending = new Map();
    this.exceptions = [];
    this.consoleErrors = [];
  }

  connect() {
    return new Promise((resolve, reject) => {
      this.ws.addEventListener('open', () => resolve(), { once: true });
      this.ws.addEventListener('error', () => reject(new Error('WebSocket 连接失败')));
      this.ws.addEventListener('message', (event) => {
        const message = JSON.parse(event.data);
        if (message.id && this.pending.has(message.id)) {
          const { resolve, reject } = this.pending.get(message.id);
          this.pending.delete(message.id);
          if (message.error) reject(new Error(`CDP ${message.method ?? ''}: ${JSON.stringify(message.error)}`));
          else resolve(message.result);
          return;
        }
        if (message.method === 'Runtime.exceptionThrown') {
          const details = message.params.exceptionDetails;
          this.exceptions.push(details?.exception?.description || details?.text || 'exception');
        }
        if (message.method === 'Runtime.consoleAPICalled' && message.params.type === 'error') {
          const text = message.params.args.map((a) => a.value ?? a.description ?? '').join(' ');
          if (text) this.consoleErrors.push(text);
        }
      });
    });
  }

  send(method, params = {}) {
    const id = this.nextId += 1;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  async evaluate(expression) {
    const result = await this.send('Runtime.evaluate', {
      expression,
      returnByValue: true,
      awaitPromise: true,
    });
    if (result.exceptionDetails) {
      throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
    }
    return result.result.value;
  }

  close() {
    try { this.ws.close(); } catch { /* noop */ }
  }
}

async function runBrowserTests() {
  const chromePath = findChrome();
  if (!chromePath) {
    console.error('[browser-tests] 未找到 Chrome/Chromium；请设置 CHROME_BIN 后重试，或手动打开 tests/browser.html。');
    process.exitCode = 2;
    return;
  }
  console.log(`[browser-tests] 使用浏览器：${chromePath}`);

  const server = createStaticServer({ logger: () => {} });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const staticPort = server.address().port;
  const base = `http://127.0.0.1:${staticPort}`;
  const pageUrl = `${base}/tests/browser.html`;

  const debugPort = await getFreePort();
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'audition-chrome-'));
  const chromeArgs = [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--window-size=1440,900',
    `--remote-debugging-port=${debugPort}`,
    `--user-data-dir=${userDataDir}`,
    'about:blank',
  ];
  const chromeProcess = spawn(chromePath, chromeArgs, { stdio: ['ignore', 'pipe', 'pipe'] });
  let chromeStderr = '';
  chromeProcess.stderr.on('data', (chunk) => {
    chromeStderr += chunk.toString();
    if (chromeStderr.length > 12000) chromeStderr = chromeStderr.slice(-12000);
  });
  chromeProcess.stdout.on('data', () => { /* 保留管道排空 */ });

  let cdp = null;
  let exitCode = 0;
  try {
    let version = null;
    for (let i = 0; i < 80; i += 1) {
      try {
        version = await getJson(`http://127.0.0.1:${debugPort}/json/version`);
        break;
      } catch {
        await sleep(250);
      }
    }
    if (!version) throw new Error(`Chrome DevTools 端口未就绪。stderr 尾部：\n${chromeStderr.slice(-1800)}`);

    let pageTarget = null;
    for (let i = 0; i < 40; i += 1) {
      const targets = await getJson(`http://127.0.0.1:${debugPort}/json/list`);
      pageTarget = targets.find((t) => t.type === 'page' && t.webSocketDebuggerUrl);
      if (pageTarget) break;
      await sleep(250);
    }
    if (!pageTarget) throw new Error('未找到 Chrome page target');

    cdp = new CdpClient(pageTarget.webSocketDebuggerUrl);
    await cdp.connect();
    await cdp.send('Runtime.enable');
    await cdp.send('Page.enable');
    await cdp.send('Page.navigate', { url: pageUrl });

    let result = null;
    const deadline = Date.now() + 90000;
    while (Date.now() < deadline) {
      const raw = await cdp.evaluate(
        'window.__BROWSER_TEST_RESULT__ ? JSON.stringify(window.__BROWSER_TEST_RESULT__) : null',
      );
      if (raw) {
        result = JSON.parse(raw);
        break;
      }
      await sleep(400);
    }

    if (!result) {
      const bodyText = await cdp.evaluate('document.body ? document.body.innerText.slice(0, 2000) : "no body"');
      throw new Error(`浏览器测试 90s 内未产出结果。页面文本：\n${bodyText}\nChrome stderr：\n${chromeStderr.slice(-1500)}`);
    }

    console.log(`[browser-tests] 结果：${result.passed}/${result.total} 通过，${result.failed} 失败`);
    for (const item of result.results) {
      console.log(`  ${item.ok ? 'PASS' : 'FAIL'}  ${item.name}`);
      if (item.ok && item.detail) console.log(`         ${item.detail}`);
      if (!item.ok) console.log(`         ${String(item.detail).split('\n')[0]}`);
    }
    if (cdp.exceptions.length) {
      console.error('[browser-tests] 页面未捕获异常：');
      for (const e of cdp.exceptions.slice(0, 5)) console.error(`  - ${e}`);
    }

    // 同一浏览器会话再核验真实应用入口 index.html（自动运行 + 一致性按钮）。
    await verifyEntryPage(cdp, base);

    if (result.failed > 0 || cdp.exceptions.length > 0) {
      exitCode = 1;
      console.error('BROWSER_TESTS_FAILED');
    } else {
      console.log('BROWSER_TESTS_PASSED');
    }
  } catch (error) {
    console.error('[browser-tests] 运行器错误：', error.message);
    exitCode = 1;
  } finally {
    cdp?.close();
    try { chromeProcess.kill('SIGTERM'); } catch { /* noop */ }
    await new Promise((resolve) => {
      const timer = setTimeout(resolve, 4000);
      chromeProcess.on('exit', () => { clearTimeout(timer); resolve(); });
    });
    try { fs.rmSync(userDataDir, { recursive: true, force: true }); } catch { /* noop */ }
    await new Promise((resolve) => server.close(resolve));
  }
  process.exitCode = exitCode;
}

await runBrowserTests();
