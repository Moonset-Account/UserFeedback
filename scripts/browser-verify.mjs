/**
 * browser-verify.mjs — 真实浏览器核验启动器（零第三方依赖，Node >= 22 内置 fetch/WebSocket）。
 *
 * 做的事：
 *  1. 在 127.0.0.1 随机端口启动 `python3 -m http.server` 服务工作区；
 *  2. 启动本机 Chrome/Chromium（headless=new + 远程调试端口）打开 verify.html；
 *  3. 通过 Chrome DevTools Protocol 等待 verify.js 写入 window.__VERIFY_RESULT__
 *     （真实墙钟时间轮询，不使用 virtual-time，避免 iframe 模块加载与定时器竞态）；
 *  4. 保存结果 JSON、最终 DOM 与控制台日志到 .verify-out/，按 overallPass 退出。
 *
 * 既可直接 `node scripts/browser-verify.mjs`，也被 tests/browser-e2e.test.js 复用。
 * 仅访问 localhost；不联网、不安装任何依赖。
 */

import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, writeFileSync, mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import net from 'node:net';

const DEFAULT_ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');

export const CHROME_CANDIDATES = [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
];

export function findChrome() {
  if (process.env.CHROME_BIN && existsSync(process.env.CHROME_BIN)) return process.env.CHROME_BIN;
  return CHROME_CANDIDATES.find((p) => existsSync(p)) ?? null;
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

async function waitForHttp(url, { timeoutMs = 20000, expectJson = false } = {}) {
  const started = Date.now();
  let lastError = null;
  while (Date.now() - started < timeoutMs) {
    try {
      const res = await fetch(url);
      if (res.ok) return expectJson ? res.json() : true;
      lastError = new Error(`HTTP ${res.status} for ${url}`);
    } catch (err) {
      lastError = err;
    }
    await new Promise((resolve) => setTimeout(resolve, 150));
  }
  throw new Error(`等待 ${url} 超时：${lastError?.message ?? 'unknown'}`);
}

function connectCdp(wsUrl, onEvent) {
  const ws = new WebSocket(wsUrl);
  let nextId = 0;
  const pending = new Map();

  const ready = new Promise((resolve, reject) => {
    ws.addEventListener('open', () => resolve(), { once: true });
    ws.addEventListener('error', () => reject(new Error('CDP WebSocket 连接失败')));
  });

  ws.addEventListener('message', (event) => {
    let msg;
    try { msg = JSON.parse(event.data); } catch { return; }
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) reject(new Error(`CDP ${msg.method ?? ''} 错误：${JSON.stringify(msg.error)}`));
      else resolve(msg.result);
    } else if (msg.method) {
      onEvent?.(msg);
    }
  });

  function send(method, params = {}) {
    const id = ++nextId;
    return new Promise((resolve, reject) => {
      pending.set(id, { resolve, reject });
      ws.send(JSON.stringify({ id, method, params }));
    });
  }

  return {
    ready,
    send,
    close: () => ws.close(),
  };
}

/**
 * 运行浏览器核验。
 * @param {{root?: string, chromeBin?: string|null, resultTimeoutMs?: number}} [options]
 * @returns {Promise<{result: object, consoleMessages: string[], pageErrors: string[], outDir: string}>}
 */
export async function runBrowserVerification(options = {}) {
  const root = options.root ?? DEFAULT_ROOT;
  const chromeBin = options.chromeBin ?? findChrome();
  if (!chromeBin) {
    const err = new Error('未找到 Chrome/Chromium/Edge 可执行文件');
    err.code = 'NO_CHROME';
    throw err;
  }

  const outDir = join(root, '.verify-out');
  mkdirSync(outDir, { recursive: true });

  const serverPort = await getFreePort();
  const cdpPort = await getFreePort();
  const base = `http://127.0.0.1:${serverPort}`;
  const profileDir = mkdtempSync(join(tmpdir(), 'share-verify-cdp-'));

  const server = spawn('python3', [
    '-m', 'http.server', String(serverPort), '--bind', '127.0.0.1', '--directory', root,
  ], { stdio: 'ignore' });

  let chrome = null;
  const consoleMessages = [];
  const pageErrors = [];
  let chromeStderr = '';

  try {
    await waitForHttp(`${base}/verify.html`);

    chrome = spawn(chromeBin, [
      '--headless=new',
      '--no-sandbox',
      '--disable-gpu',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-extensions',
      '--disable-background-networking',
      '--disable-sync',
      `--remote-debugging-port=${cdpPort}`,
      `--user-data-dir=${profileDir}`,
      `${base}/verify.html`,
    ], { stdio: ['ignore', 'ignore', 'pipe'] });
    chrome.stderr?.on('data', (chunk) => { chromeStderr += chunk.toString(); });

    await waitForHttp(`http://127.0.0.1:${cdpPort}/json/version`, { timeoutMs: 20000, expectJson: true });

    let targets = [];
    for (let i = 0; i < 80; i += 1) {
      try {
        targets = await waitForHttp(`http://127.0.0.1:${cdpPort}/json/list`, { timeoutMs: 2000, expectJson: true });
        if (Array.isArray(targets) && targets.length > 0) break;
      } catch { /* 重试 */ }
      await new Promise((resolve) => setTimeout(resolve, 250));
    }
    const pageTarget = targets.find((t) => t.type === 'page' && t.url.includes('verify.html'))
      ?? targets.find((t) => t.type === 'page');
    if (!pageTarget?.webSocketDebuggerUrl) {
      throw new Error(`CDP 未找到页面目标。targets=${JSON.stringify(targets.slice(0, 3))}\nchrome stderr:\n${chromeStderr.slice(-1500)}`);
    }

    const cdp = connectCdp(pageTarget.webSocketDebuggerUrl, (msg) => {
      if (msg.method === 'Runtime.consoleAPICalled') {
        const text = (msg.params.args ?? [])
          .map((a) => a.value ?? a.description ?? a.unserializableValue ?? '')
          .join(' ');
        consoleMessages.push(`[console.${msg.params.type}] ${text}`);
      } else if (msg.method === 'Runtime.exceptionThrown') {
        const details = msg.params.exceptionDetails;
        pageErrors.push(details?.exception?.description ?? details?.text ?? 'unknown exception');
      }
    });
    await cdp.ready;
    await cdp.send('Runtime.enable');
    await cdp.send('Page.enable');

    const resultTimeoutMs = options.resultTimeoutMs ?? 90000;
    const deadline = Date.now() + resultTimeoutMs;
    let result = null;
    while (Date.now() < deadline) {
      const evaluated = await cdp.send('Runtime.evaluate', {
        expression: 'window.__VERIFY_RESULT__ ? JSON.stringify(window.__VERIFY_RESULT__) : null',
        returnByValue: true,
      });
      const raw = evaluated?.result?.value;
      if (raw) {
        try { result = JSON.parse(raw); } catch { /* 报告尚未写完 */ }
        if (result) break;
      }
      await new Promise((resolve) => setTimeout(resolve, 500));
    }

    let domHtml = '';
    try {
      const domEval = await cdp.send('Runtime.evaluate', {
        expression: 'document.documentElement.outerHTML',
        returnByValue: true,
      });
      domHtml = domEval?.result?.value ?? '';
    } catch { /* 忽略 DOM 抓取失败 */ }

    let screenshotPath = null;
    try {
      const shot = await cdp.send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
      if (shot?.data) {
        screenshotPath = join(outDir, 'browser-verify.png');
        writeFileSync(screenshotPath, Buffer.from(shot.data, 'base64'));
      }
    } catch { /* 截图仅为人工核验辅助，失败不影响结论 */ }
    cdp.close();

    writeFileSync(join(outDir, 'browser-verify-result.json'), JSON.stringify(result ?? { overallPass: false, fatal: '核验超时：未收到 __VERIFY_RESULT__' }, null, 2), 'utf8');
    writeFileSync(join(outDir, 'browser-verify-dom.html'), domHtml, 'utf8');
    writeFileSync(join(outDir, 'browser-console.log'),
      [...consoleMessages, ...pageErrors.map((e) => `[page-error] ${e}`)].join('\n'), 'utf8');

    if (!result) {
      throw new Error(
        `浏览器核验在 ${resultTimeoutMs}ms 内未产出结果。\n` +
        `页面异常：\n${pageErrors.slice(-10).join('\n') || '（无）'}\n` +
        `控制台：\n${consoleMessages.slice(-20).join('\n') || '（无）'}\n` +
        `Chrome stderr 尾部：\n${chromeStderr.slice(-1200)}`,
      );
    }
    return { result, consoleMessages, pageErrors, outDir };
  } finally {
    try { chrome?.kill('SIGTERM'); } catch { /* ignore */ }
    try { server.kill('SIGTERM'); } catch { /* ignore */ }
  }
}

async function main() {
  try {
    const { result, consoleMessages, pageErrors, outDir } = await runBrowserVerification();
    const s = result.summary ?? {};
    console.log('──────── CDP 浏览器核验结果 ────────');
    console.log('overallPass      :', result.overallPass);
    console.log('checks           :', `${s.checksPassed ?? '?'} / ${s.checksTotal ?? '?'}`);
    if (s.phaseA) console.log('阶段 A (32 卡)   :', JSON.stringify(s.phaseA));
    if (s.phaseB) console.log('阶段 B (45 卡+换序):', JSON.stringify(s.phaseB));
    if (pageErrors.length) console.log('页面异常：\n' + pageErrors.join('\n'));
    if (consoleMessages.length) console.log('控制台日志：\n' + consoleMessages.slice(-30).join('\n'));
    console.log('产物目录         :', outDir);
    process.exit(result.overallPass === true ? 0 : 1);
  } catch (err) {
    console.error('浏览器核验启动/执行失败：', err.message);
    process.exit(err.code === 'NO_CHROME' ? 2 : 1);
  }
}

// 仅在作为脚本直接执行时运行 CLI；被测试 import 时只导出函数。
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  void main();
}
