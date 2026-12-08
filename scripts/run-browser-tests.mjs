#!/usr/bin/env node
/**
 * 无头浏览器验收运行器（零 npm 依赖，Node >=16）：
 *   1. 用内置 Node HTTP 静态服务在 127.0.0.1 随机端口托管工作区（JS 模块 MIME 正确）；
 *   2. 找到本机 Chrome/Chromium/Edge，以 --headless --dump-dom --virtual-time-budget
 *      打开 tests/browser-tests.html（页面内真实 Canvas2D 验收会把 JSON 写入
 *      <script id="test-json"> 与 <body data-test-status>）；
 *   3. 解析结果、逐行打印、写入 .verify/browser-report.json，并按成败退出。
 *
 * 仅访问 localhost。可用 CHROME_BIN 环境变量指定浏览器可执行文件。
 */
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, writeFileSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, resolve, extname, sep } from 'node:path';
import { tmpdir } from 'node:os';
import http from 'node:http';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(join(here, '..'));
const VERIFY_DIR = join(root, '.verify');
mkdirSync(VERIFY_DIR, { recursive: true });

const log = (...args) => console.log(...args);

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.md': 'text/markdown; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.ico': 'image/x-icon',
  '.txt': 'text/plain; charset=utf-8',
};

/** 最小静态文件服务：只允许访问 root 内文件，目录回退 index.html。 */
function startStaticServer() {
  return new Promise((resolveServer, reject) => {
    const server = http.createServer((req, res) => {
      try {
        const urlPath = decodeURIComponent(new URL(req.url, 'http://127.0.0.1').pathname);
        let filePath = resolve(root, '.' + urlPath); // '.' + 绝对路径 => 以 root 为基拼接
        if (filePath !== root && !filePath.startsWith(root + sep)) {
          res.writeHead(403); res.end('forbidden'); return;
        }
        if (urlPath.endsWith('/')) filePath = join(filePath, 'index.html');
        const data = readFileSync(filePath); // 缺失/目录会抛错 -> 404
        res.writeHead(200, {
          'Content-Type': MIME[extname(filePath).toLowerCase()] ?? 'application/octet-stream',
          'Cache-Control': 'no-store',
        });
        res.end(data);
      } catch (err) {
        res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end(`not found: ${req.url}`);
      }
    });
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => resolveServer(server));
  });
}

function fail(msg, code = 2) {
  console.error(`[browser-runner] ${msg}`);
  writeFileSync(join(VERIFY_DIR, 'browser-report.json'), JSON.stringify({ ok: false, runnerError: msg }, null, 2));
  process.exit(code);
}

function waitForUrl(url, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolvePromise, reject) => {
    const attempt = () => {
      const req = http.get(url, (res) => {
        res.resume();
        if (res.statusCode === 200) resolvePromise();
        else if (Date.now() > deadline) reject(new Error(`HTTP ${res.statusCode} for ${url}`));
        else setTimeout(attempt, 150);
      });
      req.on('error', () => {
        if (Date.now() > deadline) reject(new Error(`服务未就绪: ${url}`));
        else setTimeout(attempt, 150);
      });
      req.setTimeout(2000, () => req.destroy());
    };
    attempt();
  });
}

function findBrowser() {
  if (process.env.CHROME_BIN && existsSync(process.env.CHROME_BIN)) return process.env.CHROME_BIN;
  const candidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary',
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/opt/google/chrome/chrome',
  ];
  return candidates.find((p) => existsSync(p)) ?? null;
}

function runChromeDumpDom(browserBin, url, profileDir, budgetMs = 25000) {
  const args = [
    '--headless',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-sync',
    '--disable-translate',
    '--disable-dev-shm-usage',
    '--no-sandbox',
    `--user-data-dir=${profileDir}`,
    `--virtual-time-budget=${budgetMs}`,
    '--dump-dom',
    url,
  ];
  return new Promise((resolvePromise, reject) => {
    const child = spawn(browserBin, args, { stdio: ['ignore', 'pipe', 'pipe'] });
    let stdout = '';
    let stderr = '';
    const timer = setTimeout(() => {
      child.kill('SIGKILL');
      reject(new Error('Chrome 无头运行超时（90s）'));
    }, 90000);
    child.stdout.on('data', (d) => { stdout += d.toString('utf8'); });
    child.stderr.on('data', (d) => { stderr += d.toString('utf8'); });
    child.on('error', (err) => { clearTimeout(timer); reject(err); });
    child.on('close', (code) => {
      clearTimeout(timer);
      resolvePromise({ code, stdout, stderr });
    });
  });
}

function extractReport(dom) {
  const m = /<script[^>]*id="test-json"[^>]*type="application\/json"[^>]*>([\s\S]*?)<\/script>/i.exec(dom)
    || /<script[^>]*type="application\/json"[^>]*id="test-json"[^>]*>([\s\S]*?)<\/script>/i.exec(dom);
  if (!m) return null;
  try {
    return JSON.parse(m[1].trim());
  } catch (err) {
    return { parseError: String(err), raw: m[1].slice(0, 2000) };
  }
}

const server = await startStaticServer();
const port = server.address().port;
process.on('exit', () => { try { server.close(); } catch { /* noop */ } });

try {
  const testUrl = `http://127.0.0.1:${port}/tests/browser-tests.html`;
  await waitForUrl(testUrl);
  log(`[browser-runner] 内置静态服务就绪: http://127.0.0.1:${port}/  (root=${root})`);

  const browserBin = findBrowser();
  if (!browserBin) {
    fail('未找到本机 Chrome/Chromium/Edge；可设置 CHROME_BIN 后重试，或用 bash scripts/serve.sh 后手动打开 tests/browser-tests.html。');
  }
  log(`[browser-runner] 使用浏览器: ${browserBin}`);

  const profileDir = join(tmpdir(), `waveform-chrome-${process.pid}-${Date.now()}`);
  mkdirSync(profileDir, { recursive: true });

  const { code, stdout, stderr } = await runChromeDumpDom(browserBin, testUrl, profileDir);
  const report = extractReport(stdout);

  if (!report) {
    writeFileSync(join(VERIFY_DIR, 'browser-dom.html'), stdout);
    writeFileSync(join(VERIFY_DIR, 'browser-stderr.txt'), stderr);
    fail(`未能从 Chrome DOM 输出中解析验收 JSON（chrome exit=${code}）。DOM 已保存 .verify/browser-dom.html`);
  }
  if (report.parseError || report.fatal) {
    writeFileSync(join(VERIFY_DIR, 'browser-report.json'), JSON.stringify(report, null, 2));
    fail(`浏览器验收脚本异常: ${report.parseError || report.fatal}`);
  }

  writeFileSync(join(VERIFY_DIR, 'browser-report.json'), JSON.stringify(report, null, 2));

  console.log('\n=== 浏览器真实 Canvas2D 验收（Chrome headless）===');
  console.log(`UA: ${report.userAgent ?? 'unknown'}\n`);
  for (const r of report.results ?? []) {
    console.log(`${r.ok ? 'ok  ' : 'FAIL'} ${r.id}  ${r.name}`);
    if (r.detail) console.log(`      ${r.detail.replace(/\n/g, '\n      ')}`);
  }
  console.log(`\n浏览器验收：通过 ${report.passed}/${report.total}；失败 ${report.failed}`);

  if (!report.ok) process.exitCode = 1;
  log(`报告已写入 .verify/browser-report.json`);
} catch (err) {
  fail(err && err.stack ? err.stack : String(err));
} finally {
  server.close();
}
