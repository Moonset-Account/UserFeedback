#!/usr/bin/env node
/**
 * 零依赖本地静态文件服务器（仅绑定 127.0.0.1，只服务本工作区）。
 * 用法：node scripts/serve.mjs [--port=8123] [--host=127.0.0.1]
 * 也可使用 ./serve.sh（优先 python3 -m http.server）。
 */
import http from 'node:http';
import { stat } from 'node:fs/promises';
import { createReadStream } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

function parseArgs(argv) {
  const args = { port: Number(process.env.PORT ?? 8123), host: process.env.HOST ?? '127.0.0.1' };
  for (const arg of argv.slice(2)) {
    if (arg.startsWith('--port=')) args.port = Number(arg.slice('--port='.length));
    else if (arg.startsWith('--host=')) args.host = arg.slice('--host='.length);
  }
  if (!Number.isInteger(args.port) || args.port < 0 || args.port > 65535) {
    throw new Error(`非法端口: ${args.port}`);
  }
  return args;
}

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.webp': 'image/webp',
  '.ico': 'image/x-icon',
  '.txt': 'text/plain; charset=utf-8',
  '.md': 'text/markdown; charset=utf-8',
  '.woff2': 'font/woff2',
};

function safeResolve(urlPath) {
  const decoded = decodeURIComponent(urlPath.split('?')[0]);
  const resolved = path.resolve(ROOT, '.' + decoded);
  if (resolved !== ROOT && !resolved.startsWith(ROOT + path.sep)) return null;
  return resolved;
}

const server = http.createServer(async (req, res) => {
  try {
    if (req.method !== 'GET' && req.method !== 'HEAD') {
      res.writeHead(405, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('405 Method Not Allowed');
      return;
    }
    let filePath = safeResolve(req.url || '/');
    if (!filePath) {
      res.writeHead(403); res.end('403 Forbidden'); return;
    }
    let info;
    try {
      info = await stat(filePath);
    } catch {
      // 目录或不存在 → 回退 index.html（本项目是多页静态站，这里只对根路径友好）
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('404 Not Found');
      return;
    }
    if (info.isDirectory()) filePath = path.join(filePath, 'index.html');

    const ext = path.extname(filePath).toLowerCase();
    res.writeHead(200, {
      'Content-Type': MIME[ext] ?? 'application/octet-stream',
      'Cache-Control': 'no-store', // 核验期间始终取最新文件
    });
    if (req.method === 'HEAD') { res.end(); return; }
    createReadStream(filePath).on('error', () => {
      if (!res.headersSent) res.writeHead(500);
      res.end('500 Internal Server Error');
    }).pipe(res);
  } catch (err) {
    res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
    res.end(`500 ${err.message}`);
  }
});

const { port, host } = parseArgs(process.argv);
server.listen(port, host, () => {
  const actual = server.address().port;
  // 固定前缀供 verify-browser.mjs 解析；--port=0 时也能拿到真实端口
  console.log(`SERVER_READY http://${host}:${actual}/`);
  console.log(`根目录: ${ROOT}`);
  console.log('入口:   http://' + host + ':' + actual + '/index.html');
  console.log('测试页: http://' + host + ':' + actual + '/tests/browser-tests.html');
});

function shutdown(signal) {
  console.log(`\n收到 ${signal}，停止静态服务`);
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(0), 1000).unref();
}
process.on('SIGINT', () => shutdown('SIGINT'));
process.on('SIGTERM', () => shutdown('SIGTERM'));
