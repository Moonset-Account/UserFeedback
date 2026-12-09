// =============================================================================
// scripts/browser-check.mjs —— 浏览器核验编排器（零依赖，仅 localhost）
//   1) 在 127.0.0.1 启动最小静态文件服务（带路径越界保护与正确 MIME）
//   2) 查找本机 Chrome/Chromium/Edge，以无头 --dump-dom 执行 tests/browser.test.html
//   3) 解析页面写出的 #test-results JSON，打印逐条结果并以退出码反映成败
// 用法：node scripts/browser-check.mjs        （可用 PORT、CHROME_BIN 覆盖）
// =============================================================================

import { spawn, spawnSync } from 'node:child_process';
import { createServer } from 'node:http';
import { accessSync, constants, mkdirSync, writeFileSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { dirname, extname, join, normalize, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PORT = Number(process.env.PORT || 8131);

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml; charset=utf-8',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.ico': 'image/x-icon',
  '.txt': 'text/plain; charset=utf-8'
};

function isExecutable(path) {
  try {
    accessSync(path, constants.X_OK);
    return true;
  } catch {
    return false;
  }
}

function whichCommand(cmd) {
  try {
    const result = spawnSync('/usr/bin/which', [cmd], { encoding: 'utf8' });
    return result.status === 0 ? result.stdout.trim() : null;
  } catch {
    return null;
  }
}

function findChrome() {
  if (process.env.CHROME_BIN) return process.env.CHROME_BIN;
  const candidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/usr/bin/google-chrome',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser'
  ];
  for (const candidate of candidates) {
    if (isExecutable(candidate)) return candidate;
  }
  for (const cmd of ['google-chrome', 'chromium', 'chromium-browser', 'microsoft-edge']) {
    const found = whichCommand(cmd);
    if (found && isExecutable(found)) return found;
  }
  return null;
}

const chromeBin = findChrome();
if (!chromeBin) {
  console.error('ERROR: 未找到 Chrome/Chromium/Edge；请设置 CHROME_BIN 环境变量。');
  process.exit(2);
}
console.log(`使用浏览器：${chromeBin}`);

// —— 1. 静态服务 ——
const server = createServer(async (req, res) => {
  try {
    const requestUrl = new URL(req.url || '/', 'http://127.0.0.1');
    let rel = normalize(decodeURIComponent(requestUrl.pathname)).replace(/^(\.\.[/\\])+/, '');
    if (rel === '/' || rel === '.' || rel === '') rel = 'index.html';
    const filePath = join(ROOT, rel);
    if (!filePath.startsWith(ROOT + '/') && filePath !== ROOT) {
      res.writeHead(403);
      res.end('Forbidden');
      return;
    }
    const content = await readFile(filePath);
    res.writeHead(200, { 'Content-Type': MIME[extname(filePath)] || 'application/octet-stream' });
    res.end(content);
  } catch {
    res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
    res.end('Not found');
  }
});

await new Promise((resolveListen, rejectListen) => {
  server.once('error', rejectListen);
  server.listen(PORT, '127.0.0.1', resolveListen);
});
const actualPort = server.address().port;
const base = `http://127.0.0.1:${actualPort}`;
console.log(`静态服务：${base}/index.html`);

// —— 2. 无头 Chrome ——
const tmpDir = join(ROOT, '.tmp');
mkdirSync(tmpDir, { recursive: true });
const profileDir = join(tmpDir, `chrome-profile-${process.pid}`);
mkdirSync(profileDir, { recursive: true });

const chromeArgs = [
  '--headless=new',
  '--disable-gpu',
  '--no-first-run',
  '--no-default-browser-check',
  '--disable-extensions',
  '--disable-background-networking',
  `--user-data-dir=${profileDir}`,
  '--virtual-time-budget=25000',
  '--dump-dom',
  `${base}/tests/browser.test.html`
];

console.log('启动无头 Chrome 执行浏览器核验页…');
const chrome = spawn(chromeBin, chromeArgs, { stdio: ['ignore', 'pipe', 'pipe'] });
let stdout = '';
let stderr = '';
chrome.stdout.on('data', (chunk) => { stdout += chunk.toString(); });
chrome.stderr.on('data', (chunk) => { stderr += chunk.toString(); });

const chromeCode = await new Promise((resolveClose) => {
  chrome.on('error', (error) => {
    console.error(`无法启动 Chrome：${error.message}`);
    resolveClose(-1);
  });
  chrome.on('close', (code) => resolveClose(code ?? -1));
});

writeFileSync(join(tmpDir, 'browser-dom.html'), stdout);
writeFileSync(join(tmpDir, 'chrome-stderr.log'), stderr);
console.log(`Chrome 退出码：${chromeCode}；DOM 转储 ${stdout.length} 字节（已存 .tmp/browser-dom.html）`);

// —— 3. 解析结果 ——
const match = stdout.match(/<script[^>]*id="test-results"[^>]*>([\s\S]*?)<\/script>/);
if (!match) {
  console.error('ERROR: 未找到 #test-results；浏览器测试页可能未执行完成。');
  if (stderr.trim()) console.error('--- Chrome stderr（末尾 1500 字符）---\n' + stderr.slice(-1500));
  server.close();
  process.exit(3);
}

let summary;
try {
  summary = JSON.parse(match[1]);
} catch (error) {
  console.error(`ERROR: 结果 JSON 解析失败：${error.message}`);
  server.close();
  process.exit(3);
}

for (const result of summary.results ?? []) {
  console.log(`${result.ok ? 'PASS' : 'FAIL'}  ${result.name}${result.detail ? ` —— ${result.detail}` : ''}`);
}
console.log('');
console.log(`浏览器核验：${summary.pass ?? '?'} 通过 / ${summary.fail ?? '?'} 失败（status=${summary.status}，共 ${summary.total ?? '?'} 项）`);
if (summary.metrics) console.log(`页面指标：${JSON.stringify(summary.metrics)}`);

server.close();
if (summary.status === 'pass' && chromeCode === 0) process.exit(0);
process.exit(1);
