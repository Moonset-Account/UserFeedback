#!/usr/bin/env node
/**
 * 可选视觉核验：启动本地静态服务，用 Chrome headless 对核验台、浏览器测试页、
 * 公开副本目录分别截图到 verification/screenshots/。仅访问 127.0.0.1。
 * 用法：node tools/screenshot.mjs
 */
import { spawn, spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { mkdirSync, mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { setTimeout as sleep } from 'node:timers/promises';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const outDir = join(root, 'verification', 'screenshots');
mkdirSync(outDir, { recursive: true });
const port = Number(process.env.SHOT_PORT ?? 8141);
const base = `http://127.0.0.1:${port}`;
const profile = mkdtempSync(join(tmpdir(), 'feedback-studio-shot-'));

function findBrowser() {
  if (process.env.CHROME_BIN) return process.env.CHROME_BIN;
  const candidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/usr/bin/google-chrome',
    '/usr/bin/chromium',
  ];
  for (const c of candidates) if (spawnSync('test', ['-x', c]).status === 0) return c;
  return null;
}

async function waitForServer(url, tries = 40) {
  for (let i = 0; i < tries; i += 1) {
    try {
      const res = await fetch(url, { cache: 'no-store' });
      if (res.ok) return true;
    } catch { /* waiting */ }
    await sleep(250);
  }
  return false;
}

function shoot(browser, url, outFile, width, height) {
  return new Promise((resolve, reject) => {
    const args = [
      '--headless=new',
      '--disable-gpu',
      '--no-sandbox',
      '--disable-dev-shm-usage',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-extensions',
      '--disable-background-networking',
      `--user-data-dir=${profile}`,
      `--window-size=${width},${height}`,
      '--hide-scrollbars',
      '--virtual-time-budget=12000',
      `--screenshot=${outFile}`,
      url,
    ];
    const child = spawn(browser, args, { stdio: ['ignore', 'pipe', 'pipe'] });
    let err = '';
    child.stderr.on('data', (d) => { err += d.toString(); });
    const timer = setTimeout(() => { child.kill('SIGKILL'); reject(new Error(`screenshot timeout ${url}`)); }, 45000);
    child.on('exit', (code) => {
      clearTimeout(timer);
      if (code !== 0) reject(new Error(`Chrome screenshot exit ${code} for ${url}\n${err.slice(-800)}`));
      else resolve();
    });
  });
}

const browser = findBrowser();
if (!browser) {
  console.log('[screenshot] SKIP: 未找到 Chrome/Chromium。');
  process.exit(0);
}
console.log(`[screenshot] browser: ${browser}`);

const server = spawn(process.execPath, [join(root, 'tools', 'serve.mjs'), String(port)], {
  env: { ...process.env, PORT: String(port) },
  stdio: ['ignore', 'pipe', 'pipe'],
});
try {
  if (!await waitForServer(`${base}/index.html`)) throw new Error('server not ready');
  const shots = [
    [`${base}/`, join(outDir, 'workbench.png'), 1440, 2200],
    [`${base}/test/browser-tests.html`, join(outDir, 'browser-tests.png'), 1200, 1500],
    [`${base}/dist/public/index.html`, join(outDir, 'public-index.png'), 1280, 2200],
    [`${base}/dist/public/documents/hr-policy-compendium.html`, join(outDir, 'doc-hr.png'), 1100, 1800],
  ];
  for (const [url, out, w, h] of shots) {
    await shoot(browser, url, out, w, h);
    console.log(`[screenshot] wrote ${out}`);
  }
  console.log('[screenshot] SHOTS_OK');
} catch (err) {
  console.error('[screenshot] ERROR:', err.message);
  process.exitCode = 1;
} finally {
  server.kill('SIGTERM');
  setTimeout(() => server.kill('SIGKILL'), 2000).unref();
}
