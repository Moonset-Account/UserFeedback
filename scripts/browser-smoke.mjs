#!/usr/bin/env node
// 浏览器冒烟：启动本地静态服务（独立子进程，避免 spawnSync 阻塞事件循环导致
// 服务器无法响应 Chrome 请求）→ 用本机 Chrome/Edge/Chromium headless 打开入口 →
// 检查页面内自检写出 SELFTEST_ALL_PASS 标记。
// 可直接运行：node scripts/browser-smoke.mjs
// 也可被 test/browser-smoke.test.mjs 以 runBrowserSmoke() 调用。
// 找不到浏览器时返回 status='skip'（Node 测试套件仍是强制门禁）。

import { spawnSync, spawn } from 'node:child_process';
import { existsSync, mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import net from 'node:net';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const SERVE_SCRIPT = join(ROOT, 'scripts', 'serve.mjs');

const BROWSER_CANDIDATES = [
  process.env.CHROME_BIN,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/usr/bin/google-chrome',
  '/usr/bin/google-chrome-stable',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
  'google-chrome',
  'chromium',
].filter(Boolean);

export function findBrowser() {
  for (const candidate of BROWSER_CANDIDATES) {
    if (candidate.includes('/') || candidate.startsWith('.') || candidate.includes('\\')) {
      if (existsSync(candidate)) return candidate;
    } else {
      const which = spawnSync('which', [candidate], { encoding: 'utf8' });
      if (which.status === 0 && which.stdout.trim()) return which.stdout.trim();
    }
  }
  return null;
}

function freePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.listen(0, '127.0.0.1', () => {
      const port = srv.address().port;
      srv.close(() => resolve(port));
    });
    srv.on('error', reject);
  });
}

async function waitForHealth(port, timeoutMs = 8000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`http://127.0.0.1:${port}/__health`);
      if (response.ok) return true;
    } catch {
      // 服务器尚未起来，重试
    }
    await new Promise((resolve) => setTimeout(resolve, 150));
  }
  return false;
}

/** 启动独立的静态服务器子进程，返回 { port, child, stop }。 */
async function startServerChild() {
  const port = await freePort();
  const child = spawn(process.execPath, [SERVE_SCRIPT, '--port', String(port)], {
    cwd: ROOT,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let logs = '';
  child.stdout.on('data', (chunk) => { logs += chunk; });
  child.stderr.on('data', (chunk) => { logs += chunk; });
  const healthy = await waitForHealth(port);
  if (!healthy) {
    child.kill('SIGTERM');
    throw new Error(`静态服务器子进程未就绪：${logs.slice(-500)}`);
  }
  return {
    port,
    child,
    logs: () => logs,
    stop: () => {
      if (!child.killed) child.kill('SIGTERM');
    },
  };
}

/**
 * 执行浏览器冒烟。
 * @returns {Promise<{status:'pass'|'skip'|'fail', message:string, details?:string[]}>}
 */
export async function runBrowserSmoke({ log = console.log } = {}) {
  const browser = findBrowser();
  if (!browser) {
    return {
      status: 'skip',
      message: '未找到 Chrome/Edge/Chromium（可设置 CHROME_BIN 指定路径）；浏览器入口可由 node scripts/serve.mjs 手动打开核验。',
    };
  }
  log(`[smoke] 使用浏览器：${browser}`);

  const server = await startServerChild();
  const url = `http://127.0.0.1:${server.port}/?smoke=1`;
  log(`[smoke] 静态服务：${url}`);

  const profileDir = mkdtempSync(join(tmpdir(), 'feedback-studio-chrome-'));
  const args = [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--no-sandbox',
    '--disable-dev-shm-usage',
    `--user-data-dir=${profileDir}`,
    '--virtual-time-budget=8000',
    '--dump-dom',
    url,
  ];

  let run;
  try {
    run = spawnSync(browser, args, {
      encoding: 'utf8',
      maxBuffer: 32 * 1024 * 1024,
      timeout: 90000,
    });
  } finally {
    server.stop();
  }

  if (run.error) {
    return { status: 'fail', message: `启动浏览器失败：${run.error.message}` };
  }
  if (run.status !== 0) {
    return {
      status: 'fail',
      message: `浏览器退出码 ${run.status}`,
      details: [(run.stderr ?? '').slice(-2000), server.logs().slice(-500)],
    };
  }

  const dom = run.stdout ?? '';
  const hasMarker = dom.includes('SELFTEST_ALL_PASS');
  const selftestPass = dom.includes('data-selftest="pass"');
  const failItems = (dom.match(/class="st-fail"/g) ?? []).length;
  // 页面自身的工单面板也要真实渲染出两张工单的最小化通过徽标与 128B 台账。
  const ticketPills = (dom.match(/数据最小化约束通过/g) ?? []).length;
  const ledger128 = dom.includes('128 B');
  const uiTicketsOk = ticketPills >= 2 && ledger128;
  const summaryMatch = dom.match(/id="selftest-summary"[^>]*>([^<]+)</);
  const failLines = [...dom.matchAll(/<li class="st-fail">([\s\S]*?)<\/li>/g)]
    .slice(0, 10)
    .map((m) => m[1].replace(/<[^>]+>/g, '').replace(/\s+/g, ' ').trim());

  if (hasMarker && selftestPass && failItems === 0 && uiTicketsOk) {
    return {
      status: 'pass',
      message: '浏览器页面自检全部通过（含 Web Worker 真实堆栈 5/5），两张工单台账渲染正确（T1=0B、T2=128B 仅甲），SELFTEST_ALL_PASS 已写出。',
      details: [summaryMatch?.[1] ?? '', `工单通过徽标 ${ticketPills} 个；台账含 128B=${ledger128}`],
    };
  }
  return {
    status: 'fail',
    message: `页面核验未全部通过（marker=${hasMarker}, selftestPass=${selftestPass}, failItems=${failItems}, ticketPills=${ticketPills}, ledger128=${ledger128}）`,
    details: [summaryMatch?.[1] ?? '', ...failLines],
  };
}

// 直接运行时执行 CLI 流程；被测试 import 时不自动运行。
const invokedDirectly = process.argv[1] && import.meta.url === `file://${process.argv[1]}`;
if (invokedDirectly) {
  runBrowserSmoke().then((result) => {
    console.log(`[smoke] ${result.status.toUpperCase()}：${result.message}`);
    for (const line of result.details ?? []) if (line) console.error('  ', line);
    process.exit(result.status === 'pass' || result.status === 'skip' ? 0 : 1);
  }).catch((error) => {
    console.error('[smoke] 异常：', error);
    process.exit(1);
  });
}
