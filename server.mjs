#!/usr/bin/env node
/**
 * 本地静态服务（仅绑定 127.0.0.1）。
 *
 * 路由：
 *   /                       索引页（指向两代入口与测试说明）
 *   /entry/R1/              旧页入口（第 1 代）
 *   /entry/R2/              新页入口（第 2 代）
 *   /releases/*.bin         4096 字节发布物块
 *   /releases/manifest.json 发布清单
 *
 * 服务端不持有任何会话状态：每一页只从自己的入口拿到修订号。
 * 这样“两个页签交错打开同一个功能”时，不会互相串代。
 */
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { buildSite } from './tools/build-blocks.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)));
const PUBLIC_DIR = path.join(ROOT, 'public');

const MIME = new Map([
  ['.html', 'text/html; charset=utf-8'],
  ['.mjs', 'text/javascript; charset=utf-8'],
  ['.js', 'text/javascript; charset=utf-8'],
  ['.css', 'text/css; charset=utf-8'],
  ['.json', 'application/json; charset=utf-8'],
  ['.bin', 'application/octet-stream'],
  ['.svg', 'image/svg+xml'],
  ['.txt', 'text/plain; charset=utf-8'],
]);

function send(res, status, body, headers = {}) {
  res.writeHead(status, {
    'cache-control': 'no-store',
    'x-content-type-options': 'nosniff',
    ...headers,
  });
  res.end(body);
}

function safeResolve(root, pathname) {
  const decoded = decodeURIComponent(pathname);
  const normalized = path.posix.normalize(decoded);
  if (normalized.includes('\0')) return null;
  const resolved = path.resolve(root, '.' + normalized);
  const prefix = root + path.sep;
  if (resolved !== root && !resolved.startsWith(prefix)) return null;
  return resolved;
}

export function createServer({ publicDir = PUBLIC_DIR } = {}) {
  return http.createServer((req, res) => {
    if (req.method !== 'GET' && req.method !== 'HEAD') {
      send(res, 405, 'method not allowed', { allow: 'GET, HEAD' });
      return;
    }

    let pathname;
    try {
      pathname = new URL(req.url, 'http://127.0.0.1').pathname;
    } catch {
      send(res, 400, 'bad request');
      return;
    }

    if (pathname === '/' || pathname === '') {
      send(res, 200, indexPage(), { 'content-type': MIME.get('.html') });
      return;
    }

    let target = safeResolve(publicDir, pathname);
    if (!target) {
      send(res, 400, 'bad path');
      return;
    }

    let stat;
    try {
      stat = fs.statSync(target);
      if (stat.isDirectory()) {
        target = path.join(target, 'index.html');
        stat = fs.statSync(target);
      }
    } catch {
      send(res, 404, 'not found', { 'content-type': 'text/plain; charset=utf-8' });
      return;
    }

    const type = MIME.get(path.extname(target).toLowerCase()) ?? 'application/octet-stream';
    const body = fs.readFileSync(target);
    send(res, 200, req.method === 'HEAD' ? undefined : body, {
      'content-type': type,
      'content-length': String(body.length),
    });
  });
}

function indexPage() {
  return `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>印版站 · 本地演示</title>
<style>
  body { font: 15px/1.65 -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif;
         max-width: 760px; margin: 48px auto; padding: 0 20px; color: #1b2430; }
  h1 { font-size: 22px; }
  .card { border: 1px solid #d9dee5; border-radius: 12px; padding: 16px 20px; margin: 14px 0; }
  a { color: #1f6feb; }
  code { font-family: ui-monospace, Menlo, monospace; background: #f1f3f6;
         padding: 1px 5px; border-radius: 5px; }
  .muted { color: #5b6774; font-size: 13px; }
</style>
</head>
<body>
<h1>印版站 · 两代不可拆散发布物</h1>
<p class="muted">本地静态演示，全部为合成数据；服务只绑定 127.0.0.1。</p>
<div class="card">
  <strong>入口（每页各自烘焙修订号）</strong>
  <ul>
    <li><a href="/entry/R1/">旧页入口 R1</a> — 第 1 代发布物</li>
    <li><a href="/entry/R2/">新页入口 R2</a> — 第 2 代发布物</li>
  </ul>
  <p class="muted">入口可读时，页面不会请求任何可选块（0 次）。点击“打开校签”后，
  每页最多取本页同代的两个 4096 字节块，功能正文上限 8192 字节。</p>
</div>
<div class="card">
  <strong>发布物</strong>
  <ul>
    <li><a href="/releases/manifest.json">manifest.json</a></li>
    <li><code>/releases/R1.layout.bin</code> + <code>/releases/R1.verify.bin</code></li>
    <li><code>/releases/R2.layout.bin</code> + <code>/releases/R2.verify.bin</code></li>
  </ul>
</div>
<div class="card">
  <strong>运行与核验</strong>
  <p class="muted">见仓库根目录的 <code>README.md</code>；自动化测试：<code>npm test</code>。</p>
</div>
</body>
</html>`;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  // 启动前确保入口页与发布物齐备（幂等，重复启动不会改内容）。
  buildSite();
  const port = Number.parseInt(process.env.PORT ?? '8080', 10);
  const host = '127.0.0.1';
  const server = createServer();
  server.listen(port, host, () => {
    const address = server.address();
    console.log(`印版站已启动：http://${host}:${address.port}/`);
    console.log(`  旧页入口：http://${host}:${address.port}/entry/R1/`);
    console.log(`  新页入口：http://${host}:${address.port}/entry/R2/`);
    console.log('按 Ctrl+C 结束。');
  });
}
