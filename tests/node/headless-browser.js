#!/usr/bin/env node
/**
 * headless-browser.js — 可选的浏览器端自动化核验驱动（零依赖，Node >= 16）。
 *
 * 做三件事：
 *  1. 在 127.0.0.1 随机端口启动只服务本工作区的静态文件服务器；
 *  2. 用本机 Chrome/Chromium 无头模式 --dump-dom 打开 /tests.html，
 *     解析测试页写出的 `TEST_RESULT pass=.. fail=..`；
 *  3. 再打开 /index.html 做入口冒烟，确认自动核验报告渲染出“通过 + 0 残留”。
 *
 * 用法：node tests/node/headless-browser.js
 * 可选环境变量：CHROME_BIN=/path/to/chrome  PORT=8124
 * 本脚本只访问 127.0.0.1，不联网、不读取凭据。
 */

import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.md': 'text/markdown; charset=utf-8',
  '.sh': 'text/plain; charset=utf-8',
};

function startServer() {
  const server = http.createServer((req, res) => {
    let pathname;
    try {
      pathname = new URL(req.url, 'http://127.0.0.1').pathname;
    } catch {
      res.writeHead(400);
      return res.end('bad request');
    }
    if (pathname === '/') pathname = '/index.html';
    const filePath = path.normalize(path.join(root, decodeURIComponent(pathname)));
    if (!filePath.startsWith(root)) {
      res.writeHead(403);
      return res.end('forbidden');
    }
    fs.readFile(filePath, (err, data) => {
      if (err) {
        res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
        return res.end(`404 not found: ${pathname}`);
      }
      res.writeHead(200, { 'Content-Type': MIME[path.extname(filePath)] || 'application/octet-stream' });
      res.end(data);
    });
  });
  return new Promise((resolve, reject) => {
    server.on('error', reject);
    server.listen(Number(process.env.PORT || 0), '127.0.0.1', () => resolve(server));
  });
}

function findChrome() {
  if (process.env.CHROME_BIN && fs.existsSync(process.env.CHROME_BIN)) return process.env.CHROME_BIN;
  const candidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/Applications/Brave Browser.app/Contents/MacOS/Brave Browser',
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/opt/google/chrome/chrome',
  ];
  return candidates.find((p) => {
    try { return fs.existsSync(p); } catch { return false; }
  }) || null;
}

function dumpDom(chrome, url, headlessMode) {
  const args = [
    headlessMode ? `--headless=${headlessMode}` : '--headless',
    '--disable-gpu',
    '--no-sandbox',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--virtual-time-budget=20000',
    '--dump-dom',
    url,
  ];
  const r = spawnSync(chrome, args, {
    encoding: 'utf8',
    maxBuffer: 128 * 1024 * 1024,
    timeout: 90000,
  });
  if (r.error) return { error: String(r.error) };
  return { dom: r.stdout || '', stderr: r.stderr || '', status: r.status };
}

function main() {
  const chrome = findChrome();
  if (!chrome) {
    console.error('未找到 Chrome/Chromium。请安装 Chrome，或用 CHROME_BIN 指定可执行文件；');
    console.error('也可以直接用 python3 -m http.server 8123 后在浏览器打开 tests.html 查看结果。');
    return 2;
  }
  console.log(`使用浏览器：${chrome}`);

  return startServer().then((server) => {
    const port = server.address().port;
    const base = `http://127.0.0.1:${port}`;
    let exitCode = 0;
    try {
      // 1) 浏览器测试套件（新版 headless 失败时回退旧版 headless）
      let t = dumpDom(chrome, `${base}/tests.html`, 'new');
      if (!/TEST_RESULT/.test(t.dom || '') && /headless/.test(t.stderr || '')) {
        t = dumpDom(chrome, `${base}/tests.html`, '');
      }
      const m = (t.dom || '').match(/TEST_RESULT pass=(\d+) fail=(\d+)/);
      if (!m) {
        const dumpPath = path.join(os.tmpdir(), 'mlex-tests-dom.html');
        fs.writeFileSync(dumpPath, t.dom || '(empty)');
        console.error('未能从 tests.html 解析测试结果。DOM 已保存到', dumpPath);
        console.error('Chrome stderr（前 1500 字）：\n', (t.stderr || '').slice(0, 1500));
        exitCode = 2;
      } else {
        const pass = Number(m[1]);
        const fail = Number(m[2]);
        const failBlocks = (t.dom.match(/class="test-case fail"/g) || []).length;
        console.log(`[浏览器测试] pass=${pass} fail=${fail}（失败用例块=${failBlocks}）`);
        if (fail !== 0 || failBlocks !== 0) exitCode = 1;
      }

      // 2) 入口冒烟：index.html 加载后应自动跑完修复版全量核验
      let idx = dumpDom(chrome, `${base}/index.html`, 'new');
      if (!/修复版导出核验通过/.test(idx.dom || '') && /headless/.test(idx.stderr || '')) {
        idx = dumpDom(chrome, `${base}/index.html`, '');
      }
      const dom = idx.dom || '';
      const smokeOk = dom.includes('修复版导出核验通过')
        && dom.includes('id="stat-residue"')
        && /id="stat-residue"[^>]*>\s*0 处/.test(dom)
        && dom.includes('paragraph-report');
      if (smokeOk) {
        console.log('[入口冒烟] index.html 自动核验已渲染：32 段报告、残留 0 处 ✓');
      } else {
        const dumpPath = path.join(os.tmpdir(), 'mlex-index-dom.html');
        fs.writeFileSync(dumpPath, dom || '(empty)');
        console.error('[入口冒烟] 未检测到自动核验通过标志，DOM 已保存到', dumpPath);
        console.error('Chrome stderr（前 1500 字）：\n', (idx.stderr || '').slice(0, 1500));
        exitCode = exitCode || 1;
      }
    } finally {
      server.close();
    }
    return exitCode;
  }).catch((err) => {
    console.error('驱动运行失败：', err);
    return 2;
  });
}

const code = main();
if (code instanceof Promise) {
  code.then((c) => process.exit(c));
} else {
  process.exit(code);
}
