#!/usr/bin/env node
/**
 * 通用无头截图助手（零依赖）：自动起本地静态服务，用本机 Chrome 截图指定页面。
 * 用法： node scripts/screenshot.mjs <path> <out-png> [width] [height] [virtualTimeMs]
 * 例：   node scripts/screenshot.mjs index.html?zoom=3 .verify/index.png 1280 1000
 */
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, resolve } from 'node:path';
import { tmpdir } from 'node:os';
import net from 'node:net';
import http from 'node:http';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..');

const [pagePath, outArg, widthArg, heightArg, budgetArg] = process.argv.slice(2);
if (!pagePath || !outArg) {
  console.error('用法: node scripts/screenshot.mjs <path> <out-png> [width] [height] [virtualTimeMs]');
  process.exit(2);
}
const width = Number(widthArg ?? 1280);
const height = Number(heightArg ?? 900);
const budget = Number(budgetArg ?? 12000);
const outPng = resolve(process.cwd(), outArg);
mkdirSync(dirname(outPng), { recursive: true });

function getFreePort() {
  return new Promise((res, rej) => {
    const s = net.createServer();
    s.listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => res(p)); });
    s.on('error', rej);
  });
}
const waitForUrl = (url) => new Promise((resolve, reject) => {
  const deadline = Date.now() + 15000;
  const attempt = () => {
    const req = http.get(url, (r) => { r.resume(); r.statusCode === 200 ? resolve() : retry(); });
    req.on('error', retry);
    req.setTimeout(2000, () => req.destroy());
    function retry() { Date.now() > deadline ? reject(new Error('server not ready')) : setTimeout(attempt, 150); }
  };
  attempt();
});
function findBrowser() {
  if (process.env.CHROME_BIN && existsSync(process.env.CHROME_BIN)) return process.env.CHROME_BIN;
  return [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/usr/bin/google-chrome', '/usr/bin/chromium',
  ].find((p) => existsSync(p)) ?? null;
}

const port = await getFreePort();
const server = spawn('python3', ['-m', 'http.server', String(port), '--bind', '127.0.0.1'], { cwd: root, stdio: 'ignore' });
try {
  const url = `http://127.0.0.1:${port}/${pagePath.replace(/^\//, '')}`;
  await waitForUrl(url);
  const bin = findBrowser();
  if (!bin) { console.error('未找到 Chrome/Chromium'); process.exit(2); }
  const profile = join(tmpdir(), `waveform-shot-${process.pid}-${Date.now()}`);
  const args = [
    '--headless', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
    '--disable-extensions', '--no-sandbox',
    `--user-data-dir=${profile}`,
    `--window-size=${width},${height}`,
    `--virtual-time-budget=${budget}`,
    `--screenshot=${outPng}`,
    url,
  ];
  await new Promise((resolve, reject) => {
    const ch = spawn(bin, args, { stdio: ['ignore', 'pipe', 'pipe'] });
    let err = '';
    ch.stderr.on('data', (d) => { err += d; });
    const t = setTimeout(() => { ch.kill('SIGKILL'); reject(new Error('screenshot timeout')); }, 60000);
    ch.on('close', (code) => { clearTimeout(t); code === 0 ? resolve() : reject(new Error(`chrome exit ${code}: ${err.slice(-800)}`)); });
    ch.on('error', reject);
  });
  console.log(`截图已保存: ${outPng}`);
} finally {
  server.kill('SIGTERM');
}
