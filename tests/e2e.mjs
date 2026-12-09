#!/usr/bin/env node
/*
 * e2e.mjs —— 真实浏览器端到端校验（本机 Chrome 无头模式 + 本机静态服务）
 *
 * 步骤：
 *  1. 在 127.0.0.1 的随机端口启动本仓库的静态服务（不监听外网）。
 *  2. 用本机 Chrome 以无头模式打开 tests/browser-check.html，
 *     给足虚拟时间预算让页面内的真实 localStorage / storage 事件 / DOM 交互跑完。
 *  3. 解析 Chrome 输出的 DOM，读取每项检查结果与总计事件数。
 *
 * 只访问 localhost，不联网、不安装任何东西。若本机没有 Chrome，会打印提示并以退出码 2 结束。
 */

import { spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

const CHROME_CANDIDATES = [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
];

const TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
};

function startServer() {
  return new Promise((resolve) => {
    const server = http.createServer((req, res) => {
      const url = new URL(req.url, 'http://127.0.0.1');
      let pathname = decodeURIComponent(url.pathname);
      if (pathname === '/' || pathname === '') pathname = '/index.html';
      const target = path.join(ROOT, path.normalize(pathname));
      if (!target.startsWith(ROOT + path.sep) && target !== ROOT) {
        res.writeHead(403, { 'content-type': 'text/plain' }).end('forbidden');
        return;
      }
      fs.readFile(target, (err, data) => {
        if (err) {
          res.writeHead(404, { 'content-type': 'text/plain; charset=utf-8' }).end('not found');
          return;
        }
        res.writeHead(200, {
          'content-type': TYPES[path.extname(target).toLowerCase()] || 'application/octet-stream',
          'cache-control': 'no-store',
        });
        res.end(data);
      });
    });
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address();
      resolve({ server, port });
    });
  });
}

function findChrome() {
  return CHROME_CANDIDATES.find((p) => fs.existsSync(p)) || null;
}

function runChrome(chrome, url) {
  return new Promise((resolve, reject) => {
    const args = [
      '--headless=new',
      '--disable-gpu',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-extensions',
      '--disable-background-networking',
      '--disable-sync',
      '--metrics-recording-only',
      '--user-data-dir=' + fs.mkdtempSync(path.join('/tmp', 'proof-e2e-')),
      '--virtual-time-budget=15000',
      '--dump-dom',
      url,
    ];
    const child = spawn(chrome, args, { stdio: ['ignore', 'pipe', 'pipe'] });
    let stdout = '';
    let stderr = '';
    const timer = setTimeout(() => child.kill('SIGKILL'), 60000);
    child.stdout.on('data', (chunk) => (stdout += chunk));
    child.stderr.on('data', (chunk) => (stderr += chunk));
    child.on('error', reject);
    child.on('close', (code) => {
      clearTimeout(timer);
      resolve({ code, stdout, stderr });
    });
  });
}

function decodeEntities(text) {
  return text
    .replace(/&nbsp;/g, ' ')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&amp;/g, '&');
}

function parseResults(dom) {
  const rows = [...dom.matchAll(/<div class="row (ok|fail)">([\s\S]*?)<\/div>\s*<\/div>|<div class="row (ok|fail)">([\s\S]*?)<\/div>/g)];
  const items = [];
  for (const m of rows) {
    const cls = m[1] || m[3];
    const body = m[2] || m[4] || '';
    const nameMatch = body.match(/<strong>([\s\S]*?)<\/strong>/);
    const detailMatch = body.match(/<div class="detail">([\s\S]*?)<\/div>/);
    if (!nameMatch) continue;
    items.push({
      ok: cls === 'ok',
      name: decodeEntities(nameMatch[1]).trim(),
      detail: detailMatch ? decodeEntities(detailMatch[1]).trim() : '',
    });
  }
  return items;
}

async function main() {
  const chrome = findChrome();
  if (!chrome) {
    console.error('未找到本机 Chrome/Chromium/Edge，无法做真实浏览器校验。');
    console.error('可用 `node --test tests/unit.test.mjs` 先跑协议层测试。');
    process.exitCode = 2;
    return;
  }

  const { server, port } = await startServer();
  const url = `http://127.0.0.1:${port}/tests/browser-check.html`;
  console.log(`本机服务：http://127.0.0.1:${port}`);
  console.log(`浏览器：${chrome}`);
  console.log(`校验页：${url}\n`);

  let result;
  try {
    result = await runChrome(chrome, url);
  } finally {
    server.close();
  }

  const done = /data-check-done="(pass|fail|error)"/.exec(result.stdout);
  const state = done ? done[1] : 'unknown';
  const items = parseResults(result.stdout);
  const summary = /id="summary"[^>]*>([\s\S]*?)<\/div>/.exec(result.stdout);

  for (const item of items) {
    const head = item.ok ? '✔' : '✖';
    console.log(`${head} ${item.name}${item.detail ? `\n      ${item.detail}` : ''}`);
  }
  const failures = items.filter((i) => !i.ok);
  console.log(
    `\n合计：${items.length} 项，失败 ${failures.length} 项；页面状态 ${state}；Chrome 退出码 ${result.code}`,
  );
  if (summary) console.log(`页面摘要：${decodeEntities(summary[1]).trim()}`);

  if (state !== 'pass' || items.length === 0) {
    console.log('\n--- 页面 DOM 里未发现可解析结果，以下为原始输出片段 ---');
    console.log(result.stdout.slice(0, 2000));
    if (result.stderr) console.log(`\nChrome stderr:\n${result.stderr.slice(0, 1000)}`);
    process.exitCode = 1;
    return;
  }
  if (failures.length > 0) process.exitCode = 1;
}

main().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
