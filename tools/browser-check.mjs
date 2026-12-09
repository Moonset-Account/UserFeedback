#!/usr/bin/env node
/**
 * 真实浏览器冒烟/核验（可选增强）：
 *  1. 启动 tools/serve.mjs（127.0.0.1 回环）；
 *  2. 用本机 Chrome/Chromium headless --dump-dom 打开
 *     /test/browser-tests.html 与 / 核验台；
 *  3. 断言页面渲染出 ALL_BROWSER_TESTS_PASSED 与 WORKBENCH_REPLAY_OK 标记。
 * 找不到浏览器二进制时打印 SKIP 并以 0 退出（Node 测试仍是主验收手段）。
 * 可用 CHROME_BIN 指定浏览器路径，BROWSER_CHECK_PORT 指定端口。
 */
import { spawn, spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { setTimeout as sleep } from 'node:timers/promises';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const port = Number(process.env.BROWSER_CHECK_PORT ?? 8137);
const base = `http://127.0.0.1:${port}`;
const chromeProfile = mkdtempSync(join(tmpdir(), 'feedback-studio-chrome-'));

function findBrowser() {
  if (process.env.CHROME_BIN) return process.env.CHROME_BIN;
  const candidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/usr/bin/google-chrome',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/opt/google/chrome/chrome',
  ];
  for (const c of candidates) {
    const r = spawnSync('test', ['-x', c]);
    if (r.status === 0) return c;
  }
  for (const cmd of ['google-chrome', 'chromium', 'chromium-browser']) {
    const r = spawnSync('which', [cmd]);
    if (r.status === 0) return r.stdout.toString().trim();
  }
  return null;
}

async function waitForServer(url, tries = 40) {
  for (let i = 0; i < tries; i += 1) {
    try {
      const res = await fetch(url, { cache: 'no-store' });
      if (res.ok || res.status === 404) return true;
    } catch {
      /* 服务尚未起来 */
    }
    await sleep(250);
  }
  return false;
}

function dumpDom(browser, url, budgetMs = 12000) {
  return new Promise((resolve, reject) => {
    const args = [
      '--headless=new',
      '--disable-gpu',
      '--no-sandbox',
      '--disable-dev-shm-usage',
      '--disable-software-rasterizer',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-extensions',
      '--disable-background-networking',
      '--disable-breakpad',
      '--disable-crash-reporter',
      `--user-data-dir=${chromeProfile}`,
      '--virtual-time-budget=12000',
      `--timeout=${budgetMs}`,
      '--dump-dom',
      url,
    ];
    const child = spawn(browser, args, { stdio: ['ignore', 'pipe', 'pipe'] });
    let out = '';
    let err = '';
    child.stdout.on('data', (d) => { out += d.toString(); });
    child.stderr.on('data', (d) => { err += d.toString(); });
    const timer = setTimeout(() => {
      child.kill('SIGKILL');
      reject(new Error(`Chrome dump-dom 超时: ${url}\n${err.slice(-800)}`));
    }, budgetMs + 20000);
    child.on('exit', (code) => {
      clearTimeout(timer);
      if (code !== 0) reject(new Error(`Chrome 退出码 ${code} for ${url}\n${err.slice(-1200)}`));
      else resolve(out);
    });
  });
}

/** Chrome headless 在高负载机器上偶发启动/虚拟时钟超时，单页最多重试 2 次。 */
async function dumpDomRetry(browser, url, label) {
  let lastErr;
  for (let attempt = 1; attempt <= 2; attempt += 1) {
    try {
      return await dumpDom(browser, url);
    } catch (err) {
      lastErr = err;
      console.warn(`[browser-check] ${label} 第 ${attempt} 次抓取失败：${err.message.split('\n')[0]}；${attempt === 1 ? '1s 后重试…' : '放弃。'}`);
      if (attempt === 1) await sleep(1000);
    }
  }
  throw lastErr;
}

const browser = findBrowser();
if (!browser) {
  console.log('[browser-check] SKIP: 未找到 Chrome/Chromium（可设置 CHROME_BIN）。Node 测试与 CLI 回放不受影响。');
  process.exit(0);
}
console.log(`[browser-check] 使用浏览器: ${browser}`);

const server = spawn(process.execPath, [join(root, 'tools', 'serve.mjs'), String(port)], {
  env: { ...process.env, PORT: String(port) },
  stdio: ['ignore', 'pipe', 'pipe'],
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d.toString(); });
server.stderr.on('data', (d) => { serverLog += d.toString(); });

let failed = false;
try {
  const up = await waitForServer(`${base}/index.html`);
  if (!up) throw new Error(`静态服务未在 ${base} 就绪\n${serverLog}`);
  console.log(`[browser-check] 静态服务已就绪: ${base}`);

  const testDom = await dumpDomRetry(browser, `${base}/test/browser-tests.html`, 'browser-tests');
  if (!testDom.includes('ALL_BROWSER_TESTS_PASSED')) {
    failed = true;
    console.error('[browser-check] ✗ browser-tests 页面未出现 ALL_BROWSER_TESTS_PASSED 标记。');
    const m = testDom.match(/<div id="summary"[^>]*>([\s\S]*?)<\/div>/);
    console.error('summary:', m ? m[1].slice(0, 500) : '(未找到 summary)');
  } else {
    const dm = testDom.match(/data-passed="(\d+)"\s+data-failed="(\d+)"/);
    console.log(`[browser-check] ✓ test/browser-tests.html → ALL_BROWSER_TESTS_PASSED${dm ? ` (passed=${dm[1]}, failed=${dm[2]})` : ''}`);
  }

  const homeDom = await dumpDomRetry(browser, `${base}/`, 'workbench');
  if (!homeDom.includes('WORKBENCH_REPLAY_OK')) {
    failed = true;
    console.error('[browser-check] ✗ 核验台首页未出现 WORKBENCH_REPLAY_OK 标记。');
    const m = homeDom.match(/<div id="workbench-marker"[^>]*>([\s\S]*?)<\/div>/);
    console.error('marker:', m ? m[1].slice(0, 300) : '(未找到 marker)');
  } else {
    const mm = homeDom.match(/WORKBENCH_REPLAY_OK[^\s<]*/);
    console.log(`[browser-check] ✓ 核验台首页 → ${mm ? mm[0] : 'WORKBENCH_REPLAY_OK'}`);
  }
} catch (err) {
  failed = true;
  console.error('[browser-check] ERROR:', err.message);
} finally {
  server.kill('SIGTERM');
  setTimeout(() => server.kill('SIGKILL'), 2000).unref();
}

if (failed) {
  console.error('[browser-check] BROWSER_CHECK_FAILED');
  process.exit(1);
}
console.log('[browser-check] BROWSER_CHECK_OK');
