/**
 * 可选的真实浏览器无头核验（仅当本机存在 Chrome/Chromium/Edge 时运行，否则 skip）：
 *  1. 起 loopback 静态服务；
 *  2. 用 headless Chromium 内核打开 /tests/browser.html，读取 --dump-dom，
 *     断言标题汇总为 FSYNC 16/16 PASS 且页面无失败项；
 *  3. 打开 /index.html，用虚拟时间快进自动播放脚本，断言终态 DOM 含
 *     副页版本 9、追赶字节 65、两屏一致、台账出现“旧帧丢弃 v8”。
 *
 * 该测试不下载浏览器、不访问外网；浏览器二进制只从本机标准路径或 CHROME_BIN 读取。
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { readFile, stat, mkdir } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { dirname, join, normalize, extname } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');

const BROWSER_CANDIDATES = [
  process.env.CHROME_BIN,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/Applications/Brave Browser.app/Contents/MacOS/Brave Browser',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
  '/usr/bin/google-chrome',
  '/usr/bin/google-chrome-stable',
].filter(Boolean);

function findBrowser() {
  return BROWSER_CANDIDATES.find((p) => {
    try { return existsSync(p); } catch { return false; }
  }) || null;
}

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.md': 'text/markdown; charset=utf-8',
};

async function startStaticServer() {
  const server = createServer(async (req, res) => {
    try {
      const urlPath = decodeURIComponent(new URL(req.url, 'http://127.0.0.1').pathname);
      const rel = urlPath === '/' ? '/index.html' : urlPath;
      const filePath = normalize(join(root, rel));
      if (!filePath.startsWith(root)) { res.writeHead(403); res.end(); return; }
      await stat(filePath);
      const data = await readFile(filePath);
      res.writeHead(200, { 'Content-Type': MIME[extname(filePath)] || 'application/octet-stream' });
      res.end(data);
    } catch {
      res.writeHead(404); res.end('not found');
    }
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  return server;
}

function dumpDom(bin, url, virtualTimeMs) {
  return new Promise((resolve, reject) => {
    const profileDir = join(root, 'reports', '.chrome-profile');
    mkdir(profileDir, { recursive: true }).catch(() => {});
    const args = [
      '--headless=new',
      '--disable-gpu',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-extensions',
      '--disable-dev-shm-usage',
      `--user-data-dir=${profileDir}`,
      `--virtual-time-budget=${virtualTimeMs}`,
      '--dump-dom',
      url,
    ];
    const child = spawn(bin, args, { stdio: ['ignore', 'pipe', 'pipe'] });
    let out = '';
    let err = '';
    child.stdout.on('data', (d) => { out += d.toString(); });
    child.stderr.on('data', (d) => { err += d.toString(); });
    const timer = setTimeout(() => {
      try { child.kill('SIGKILL'); } catch { /* ignore */ }
      reject(new Error(`headless 浏览器 60s 未结束。stderr 尾部：${err.slice(-500)}`));
    }, 60000);
    child.on('error', (e) => { clearTimeout(timer); reject(e); });
    child.on('close', (code) => {
      clearTimeout(timer);
      resolve({ code, out, err: err.slice(-1200) });
    });
  });
}

test('真实浏览器：tests/browser.html 在无头 Chromium 内核中 16/16 通过', async (t) => {
  const bin = findBrowser();
  t.diagnostic?.(`browser binary: ${bin || '未找到'}`);
  if (!bin) {
    t.skip('本机未发现 Chrome/Chromium/Edge；请用 bash scripts/serve.sh 后手动打开 tests/browser.html');
    return;
  }
  const server = await startStaticServer();
  t.after(() => new Promise((resolve) => server.close(resolve)));
  const port = server.address().port;

  const { code, out, err } = await dumpDom(bin, `http://127.0.0.1:${port}/tests/browser.html`, 8000);
  assert.equal(code, 0, `Chrome dump-dom 退出码 ${code}；stderr：${err}`);
  assert.match(out, /FSYNC 16\/16 PASS/, '标题应为 FSYNC 16/16 PASS');
  assert.match(out, /全部通过：16\/16/, '汇总文本应显示 16/16');
  assert.doesNotMatch(out, /test-item fail/, '不应存在失败测试项');
});

test('真实浏览器：index.html 自动播放题面样例后 DOM 呈现 v9 / 65B / 一致 / v8 被丢弃', async (t) => {
  const bin = findBrowser();
  if (!bin) {
    t.skip('本机未发现 Chrome/Chromium/Edge；主入口已由 HTTP 冒烟与共享套件覆盖');
    return;
  }
  const server = await startStaticServer();
  t.after(() => new Promise((resolve) => server.close(resolve)));
  const port = server.address().port;

  const { code, out, err } = await dumpDom(bin, `http://127.0.0.1:${port}/index.html`, 14000);
  assert.equal(code, 0, `Chrome dump-dom 退出码 ${code}；stderr：${err}`);
  // 指标卡终态（自动播放约 4.2s 完成，虚拟时间预算 14s）。
  assert.match(out, /id="sec-version"[^>]*>\s*9\s*</, '副页版本应为 9');
  assert.match(out, /id="catchup-bytes"[^>]*>\s*65\s*</, '追赶轮累计应为 65 B');
  assert.match(out, /id="total-bytes"[^>]*>\s*117\s*</, '整轮合计应为 117 B');
  assert.match(out, /两屏一致/, '应显示两屏一致');
  assert.match(out, /旧帧丢弃 v8（水位 9）/, '台账应记录迟到 v8 被丢弃');
  assert.match(out, /id="diff-ids"[^>]*>\s*\[0, 1, 2\]\s*</, '差异序号应为 [0, 1, 2]');
  // 页面内自检也应全绿。
  assert.match(out, /\d+\/16 通过/, '页面自检摘要应存在');
  assert.doesNotMatch(out, /check-badge bad/, '页面自检不应有失败徽章');
});

test('真实浏览器：secondary.html 作为独立副页加载并渲染 v7 的 37 枚标记', async (t) => {
  const bin = findBrowser();
  if (!bin) {
    t.skip('本机未发现 Chrome/Chromium/Edge；secondary.html 已由 DOM 接线契约覆盖');
    return;
  }
  const server = await startStaticServer();
  t.after(() => new Promise((resolve) => server.close(resolve)));
  const port = server.address().port;

  const { code, out, err } = await dumpDom(bin, `http://127.0.0.1:${port}/secondary.html`, 5000);
  assert.equal(code, 0, `Chrome dump-dom 退出码 ${code}；stderr：${err}`);
  assert.match(out, /<title>校屏副页/, '副页标题');
  assert.match(out, /id="s-version"[^>]*>\s*7\s*</, '副页初始高水位为 7');
  assert.match(out, /id="s-bytes"[^>]*>\s*0\s*</, '初始实收字节为 0');
  const rowCount = (out.match(/<tr class="marker-row">/g) || []).length;
  assert.equal(rowCount, 37, `副页应渲染 37 行 v7 标记，实际 ${rowCount}`);
  assert.match(out, /底0/, '首枚基线文字应渲染');
  assert.match(out, /BroadcastChannel/, '页面说明应提及同源通道');
});
