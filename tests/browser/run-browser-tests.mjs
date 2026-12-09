#!/usr/bin/env node
/**
 * tests/browser/run-browser-tests.mjs
 * 零依赖浏览器集成测试运行器：
 *  1. 启动本机 Chrome（headless）并通过 Chrome DevTools Protocol 连接；
 *  2. 打开静态服务上的 /tests/browser/run.html，读取 window.__TEST_RESULTS__；
 *  3. 再分别打开真实入口 /index.html 与 /buggy.html，调用页面暴露的
 *     window.__IME_SCENARIO__ 跑 32 轮并核对关键指标；
 *  4. 汇总控制台错误与未捕获异常，按失败数设置进程退出码。
 *
 * 用法：
 *   node tests/browser/run-browser-tests.mjs --base-url http://127.0.0.1:8765
 * 环境变量 CHROME_BIN 可指定 Chrome/Chromium 可执行文件。
 * 本脚本只连接 127.0.0.1 的本机调试端口与本地静态服务，不访问外部网络。
 */

import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import net from 'node:net';
import process from 'node:process';
import { fileURLToPath } from 'node:url';

import { buildReplayScript } from '../../src/model.js';

function parseArgs(argv) {
  const args = { baseUrl: process.env.BASE_URL || 'http://127.0.0.1:8765', chromeBin: process.env.CHROME_BIN || null };
  for (let i = 0; i < argv.length; i += 1) {
    const token = argv[i];
    if (token === '--base-url') args.baseUrl = argv[++i];
    else if (token.startsWith('--base-url=')) args.baseUrl = token.slice('--base-url='.length);
    else if (token === '--chrome-bin') args.chromeBin = argv[++i];
    else if (token.startsWith('--chrome-bin=')) args.chromeBin = token.slice('--chrome-bin='.length);
    else if (token === '--help' || token === '-h') args.help = true;
  }
  return args;
}

function findChrome() {
  if (process.env.CHROME_BIN && fs.existsSync(process.env.CHROME_BIN)) {
    return process.env.CHROME_BIN;
  }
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
  return candidates.find((candidate) => fs.existsSync(candidate)) || null;
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function getFreePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.listen(0, '127.0.0.1', () => {
      const port = server.address().port;
      server.close(() => resolve(port));
    });
    server.on('error', reject);
  });
}

async function fetchJson(url, timeoutMs = 5000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(url, { signal: controller.signal });
    return await response.json();
  } finally {
    clearTimeout(timer);
  }
}

/** 轮询 CDP HTTP 端点，直到 Chrome 完成启动并监听调试端口。 */
async function waitForJson(url, timeoutMs = 30000, intervalMs = 200, isAborted = () => false) {
  const deadline = Date.now() + timeoutMs;
  let lastError = null;
  while (Date.now() < deadline) {
    if (isAborted()) {
      throw new Error(`等待 ${url} 期间浏览器进程已退出`);
    }
    try {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 2000);
      const response = await fetch(url, { signal: controller.signal });
      clearTimeout(timer);
      if (response.ok) {
        return await response.json();
      }
      lastError = new Error(`HTTP ${response.status}`);
    } catch (error) {
      lastError = error;
    }
    await sleep(intervalMs);
  }
  const causeCode = lastError?.cause?.code || lastError?.code;
  throw new Error(
    `等待 CDP 端点超时 ${url}（最后错误: ${causeCode || lastError?.message || String(lastError)}）`,
  );
}

class CdpClient {
  constructor(webSocketUrl) {
    this.url = webSocketUrl;
    this.ws = null;
    this.nextId = 0;
    this.pending = new Map();
    this.eventHandlers = [];
  }

  connect() {
    return new Promise((resolve, reject) => {
      const ws = new WebSocket(this.url);
      this.ws = ws;
      ws.addEventListener('open', () => resolve());
      ws.addEventListener('error', (event) => reject(new Error(`CDP WebSocket 错误: ${event.message || 'error'}`)));
      ws.addEventListener('message', (event) => {
        let message;
        try {
          message = JSON.parse(typeof event.data === 'string' ? event.data : event.data.toString());
        } catch {
          return;
        }
        if (message.id && this.pending.has(message.id)) {
          const { resolve: resolvePending, reject: rejectPending } = this.pending.get(message.id);
          this.pending.delete(message.id);
          if (message.error) {
            rejectPending(new Error(`${message.error.code}: ${message.error.message}`));
          } else {
            resolvePending(message.result);
          }
          return;
        }
        if (message.method) {
          for (const handler of this.eventHandlers) {
            try {
              handler(message.method, message.params || {});
            } catch {
              /* 事件处理器异常不影响协议 */
            }
          }
        }
      });
    });
  }

  onEvent(handler) {
    this.eventHandlers.push(handler);
  }

  send(method, params = {}) {
    const id = ++this.nextId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  async evaluate(expression, { awaitPromise = false, returnByValue = true } = {}) {
    const result = await this.send('Runtime.evaluate', {
      expression,
      awaitPromise,
      returnByValue,
      timeout: 60000,
    });
    if (result.exceptionDetails) {
      const details = result.exceptionDetails;
      throw new Error(
        `页面求值异常: ${details.text || ''} ${details.exception?.description || ''}`.trim(),
      );
    }
    return result.result?.value;
  }

  async waitForReadyState(timeoutMs = 15000) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const state = await this.evaluate('document.readyState');
      if (state === 'complete' || state === 'interactive') {
        // 给模块脚本一点执行时间，由具体轮询条件兜底。
        return state;
      }
      await sleep(100);
    }
    throw new Error('等待 document.readyState 超时');
  }

  close() {
    try {
      this.ws?.close();
    } catch {
      /* ignore */
    }
  }
}

function printSuiteResults(results) {
  console.log('\n================ 浏览器集成测试结果 ================');
  for (const result of results.results) {
    const icon = result.ok ? 'PASS' : 'FAIL';
    console.log(`[${icon}] ${result.name} (${result.durationMs}ms)`);
    if (result.info) {
      console.log(`       info: ${typeof result.info === 'string' ? result.info : JSON.stringify(result.info)}`);
    }
    if (!result.ok) {
      console.log(`       ${String(result.error).split('\n').slice(0, 8).join('\n       ')}`);
    }
  }
  console.log('--------------------------------------------------');
  console.log(`合计 ${results.total} 项：通过 ${results.passed}，失败 ${results.failed}`);
}

async function waitForTestResults(cdp, timeoutMs = 90000) {
  const deadline = Date.now() + timeoutMs;
  let last = null;
  while (Date.now() < deadline) {
    last = await cdp.evaluate('window.__TEST_RESULTS__ || null');
    if (last && typeof last === 'object' && typeof last.finishedAt === 'string') {
      return last;
    }
    await sleep(250);
  }
  throw new Error(`等待 window.__TEST_RESULTS__ 超时；最后值: ${JSON.stringify(last)?.slice(0, 500)}`);
}

async function runEntrySmoke(cdp, pageLabel, url, expected) {
  console.log(`\n---- 入口冒烟：${pageLabel} ${url} ----`);
  await cdp.send('Page.navigate', { url });
  await cdp.waitForReadyState();
  // 等待应用句柄出现（模块加载 + 挂载）
  const deadline = Date.now() + 15000;
  let apiReady = false;
  while (Date.now() < deadline) {
    apiReady = await cdp.evaluate('Boolean(window.__IME_SCENARIO__)');
    if (apiReady) break;
    await sleep(150);
  }
  if (!apiReady) {
    throw new Error(`${pageLabel}: window.__IME_SCENARIO__ 未出现（应用模块可能加载失败）`);
  }

  const smoke = await cdp.evaluate(
    `(async () => {
       const api = window.__IME_SCENARIO__;
       const check = await api.play(32, { paced: false });
       const m = api.meterSummary();
       const sel = api.getComposition().readSelection();
       // 播放结束后再点“单步”：应自动从初始状态重启，第 1/2 轮各恰好 1 次插入。
       const step1 = api.step();
       const step2 = api.step();
       return {
         mode: api.mode,
         playedRounds: check.checkedRounds,
         checkOk: check.ok,
         functionalOk: check.functionalOk,
         budgetOk: check.budgetOk,
         failureCount: check.failures.length,
         firstFailures: check.failures.slice(0, 5),
         metrics: m,
         selectionAfterLastRound: sel,
         activeIsInput: document.activeElement === api.getInput(),
         stepProbe: step1 && step2 ? {
           r1: step1.round, i1: step1.insertCount,
           r2: step2.round, i2: step2.insertCount,
           focusAfterStep2: api.getList().getFocusId(),
           orderHeadAfterStep2: api.getList().currentOrderIds()[0],
         } : null,
         title: document.title,
       };
     })()`,
    { awaitPromise: true },
  );

  console.log(JSON.stringify(smoke, null, 2));
  for (const assertion of expected(smoke)) {
    if (!assertion.ok) {
      throw new Error(`${pageLabel} 冒烟断言失败: ${assertion.message}`);
    }
  }
  return smoke;
}

async function runBrowserTests(options = parseArgs(process.argv.slice(2))) {
  const args = options;
  if (args.help) {
    console.log('用法: node tests/browser/run-browser-tests.mjs [--base-url URL] [--chrome-bin PATH]');
    return 0;
  }

  const chromeBin = args.chromeBin || findChrome();
  if (!chromeBin) {
    console.error('未找到 Chrome/Chromium。请安装 Google Chrome，或用 CHROME_BIN=/path/to/browser 指定。');
    console.error('也可以直接用浏览器打开 http://127.0.0.1:<port>/tests/browser/run.html 运行同一套测试。');
    return 2;
  }

  // 先确认静态服务可达，给出清晰错误而不是让 Chrome 报一堆网络错误。
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 4000);
    const probeResponse = await fetch(`${args.baseUrl}/index.html`, { signal: controller.signal });
    clearTimeout(timer);
    if (!probeResponse.ok) {
      throw new Error(`HTTP ${probeResponse.status}`);
    }
  } catch (error) {
    console.error(`静态服务不可达: ${args.baseUrl}/index.html（${error?.message || error}）`);
    console.error('请先运行 bash scripts/serve.sh，或直接运行 node scripts/verify-all.mjs（内置静态服务）。');
    return 2;
  }

  const port = await getFreePort();
  const profileDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ime-cdp-profile-'));
  const chromeArgs = [
    '--headless=new',
    `--remote-debugging-port=${port}`,
    '--remote-debugging-address=127.0.0.1',
    `--user-data-dir=${profileDir}`,
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-sync',
    '--disable-default-apps',
    '--no-sandbox',
    '--disable-dev-shm-usage',
    'about:blank',
  ];

  console.log(`启动浏览器: ${chromeBin}`);
  const chrome = spawn(chromeBin, chromeArgs, {
    stdio: ['ignore', 'pipe', 'pipe'],
    detached: true,
  });
  let chromeStderr = '';
  let chromeSpawnError = null;
  let chromeExited = null;
  chrome.stderr.on('data', (chunk) => {
    chromeStderr += chunk.toString();
  });
  chrome.stdout.on('data', () => { /* 忽略 */ });
  chrome.on('error', (error) => {
    chromeSpawnError = error;
    console.error('Chrome 进程启动失败:', error && error.stack ? error.stack : String(error));
  });
  chrome.on('exit', (code, signal) => {
    chromeExited = { code, signal };
  });

  let cdp = null;
  let exitCode = 0;
  const consoleErrors = [];
  const exceptions = [];

  const killChrome = () => {
    try {
      process.kill(-chrome.pid, 'SIGTERM');
    } catch {
      try { chrome.kill('SIGTERM'); } catch { /* ignore */ }
    }
    setTimeout(() => {
      try { process.kill(-chrome.pid, 'SIGKILL'); } catch { /* ignore */ }
      try { fs.rmSync(profileDir, { recursive: true, force: true }); } catch { /* ignore */ }
    }, 800).unref();
  };

  try {
    const version = await waitForJson(
      `http://127.0.0.1:${port}/json/version`,
      30000,
      200,
      () => chromeExited !== null || chromeSpawnError !== null,
    );
    console.log(`Chrome CDP 就绪: ${version.Browser || 'unknown'}`);
    const targets = await waitForJson(
      `http://127.0.0.1:${port}/json/list`,
      10000,
      200,
      () => chromeExited !== null,
    );
    const pageTarget = targets.find((target) => target.type === 'page' && target.webSocketDebuggerUrl);
    if (!pageTarget) {
      throw new Error('Chrome 已启动但未找到 page 目标');
    }

    cdp = new CdpClient(pageTarget.webSocketDebuggerUrl);
    await cdp.connect();
    cdp.onEvent((method, params) => {
      if (method === 'Runtime.consoleAPICalled' && params.type === 'error') {
        consoleErrors.push(params.args?.map((a) => a.value ?? a.description ?? '').join(' ') || 'console.error');
      }
      if (method === 'Runtime.exceptionThrown') {
        exceptions.push(params.exceptionDetails?.exception?.description
          || params.exceptionDetails?.text || 'uncaught exception');
      }
    });
    await cdp.send('Runtime.enable');
    await cdp.send('Page.enable');

    // 1) 浏览器内测试套件
    const suiteUrl = `${args.baseUrl}/tests/browser/run.html`;
    console.log(`打开测试页: ${suiteUrl}`);
    await cdp.send('Page.navigate', { url: suiteUrl });
    const results = await waitForTestResults(cdp);
    printSuiteResults(results);

    if (results.failed > 0) {
      exitCode = 1;
    }

    // 2) 正确实现真实入口冒烟（32 轮 + 指标 + 输入焦点）
    const keyedSmoke = await runEntrySmoke(
      cdp,
      'index.html（正确实现）',
      `${args.baseUrl}/index.html`,
      (smoke) => [
        { ok: smoke.mode === 'keyed', message: `mode=${smoke.mode}` },
        { ok: smoke.playedRounds === 32, message: `playedRounds=${smoke.playedRounds}` },
        { ok: smoke.checkOk === true, message: `checkOk=${smoke.checkOk} failures=${smoke.failureCount}: ${smoke.firstFailures.join(' | ')}` },
        { ok: smoke.functionalOk === true, message: `functionalOk=${smoke.functionalOk}` },
        { ok: smoke.budgetOk === true, message: `budgetOk=${smoke.budgetOk} apiMax=${smoke.metrics.apiMaxPerRound}` },
        { ok: smoke.metrics.apiMaxPerRound <= 1, message: `apiMaxPerRound=${smoke.metrics.apiMaxPerRound}` },
        { ok: smoke.metrics.replayApiTotal === 32, message: `replayApiTotal=${smoke.metrics.replayApiTotal}` },
        { ok: smoke.metrics.replayCreated === 0, message: `replayCreated=${smoke.metrics.replayCreated}` },
        { ok: smoke.metrics.rowCount === 32, message: `rowCount=${smoke.metrics.rowCount}` },
        { ok: smoke.activeIsInput === true, message: 'document.activeElement 应为组合输入框' },
        { ok: smoke.selectionAfterLastRound && typeof smoke.selectionAfterLastRound.start === 'number',
          message: `selection readback=${JSON.stringify(smoke.selectionAfterLastRound)}` },
        { ok: smoke.stepProbe && smoke.stepProbe.r1 === 1 && smoke.stepProbe.i1 === 1
            && smoke.stepProbe.r2 === 2 && smoke.stepProbe.i2 === 1,
          message: `单步探针应 r1/r2 各 1 次插入: ${JSON.stringify(smoke.stepProbe)}` },
        { ok: smoke.stepProbe?.focusAfterStep2 === 'BIZ-0002',
          message: `单步第 2 轮焦点应为 BIZ-0002，实际 ${smoke.stepProbe?.focusAfterStep2}` },
        { ok: smoke.stepProbe?.orderHeadAfterStep2 === buildReplayScript({ rounds: 32 }).rounds[1].moverId,
          message: `单步第 2 轮队首应为脚本 mover ${buildReplayScript({ rounds: 32 }).rounds[1].moverId}，实际 ${smoke.stepProbe?.orderHeadAfterStep2}` },
      ],
    );
    void keyedSmoke;

    // 3) 缺陷复现入口冒烟：必须精确复现 1024
    const buggySmoke = await runEntrySmoke(
      cdp,
      'buggy.html（缺陷复现）',
      `${args.baseUrl}/buggy.html`,
      (smoke) => [
        { ok: smoke.mode === 'rebuild', message: `mode=${smoke.mode}` },
        { ok: smoke.playedRounds === 32, message: `playedRounds=${smoke.playedRounds}` },
        { ok: smoke.functionalOk === true, message: `缺陷页功能状态应延续: ${smoke.firstFailures.join(' | ')}` },
        { ok: smoke.checkOk === true, message: `rebuild 页 ok 仅要求功能延续，checkOk=${smoke.checkOk}` },
        { ok: smoke.budgetOk === false, message: `缺陷页 budgetOk 应为 false（实际 ${smoke.budgetOk}）` },
        { ok: smoke.metrics.replayApiTotal === 1024, message: `replayApiTotal=${smoke.metrics.replayApiTotal}（期望 1024）` },
        { ok: smoke.metrics.replayCreated === 1024, message: `replayCreated=${smoke.metrics.replayCreated}（期望 1024）` },
        { ok: smoke.metrics.apiMaxPerRound === 32, message: `apiMaxPerRound=${smoke.metrics.apiMaxPerRound}（期望 32）` },
        { ok: smoke.metrics.rowCount === 32, message: `rowCount=${smoke.metrics.rowCount}` },
      ],
    );
    void buggySmoke;

    // 4) 全局未捕获异常 / console.error 检查
    if (exceptions.length > 0) {
      console.error('\n[FAIL] 浏览器页面存在未捕获异常:');
      for (const item of exceptions.slice(0, 10)) console.error(`  - ${String(item).split('\n').slice(0, 4).join('\n    ')}`);
      exitCode = 1;
    }
    const meaningfulConsoleErrors = consoleErrors.filter((text) => !/favicon|Failed to load resource/i.test(text));
    if (meaningfulConsoleErrors.length > 0) {
      console.error('\n[WARN] 浏览器 console.error:');
      for (const item of meaningfulConsoleErrors.slice(0, 10)) console.error(`  - ${item.slice(0, 300)}`);
      // console.error 不作为硬失败（测试页自身可能打印预期信息），但明确展示。
    }

    console.log(`\n浏览器集成测试退出码: ${exitCode}`);
    return exitCode;
  } catch (error) {
    console.error('\n浏览器测试运行器失败:', error && error.stack ? error.stack : String(error));
    if (chromeSpawnError) {
      console.error('Chrome spawn 错误:', String(chromeSpawnError));
    }
    if (chromeExited) {
      console.error('Chrome 已退出:', JSON.stringify(chromeExited));
    }
    if (chromeStderr) {
      console.error('--- Chrome stderr 尾部 ---\n', chromeStderr.slice(-2000));
    }
    return 1;
  } finally {
    cdp?.close();
    killChrome();
    await sleep(300);
  }
}

const invokedDirectly = process.argv[1]
  && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);

if (invokedDirectly) {
  runBrowserTests()
    .then((code) => {
      process.exitCode = code ?? 0;
    })
    .catch((error) => {
      console.error(error);
      process.exitCode = 1;
    });
}

export { runBrowserTests };
