#!/usr/bin/env node
/* 零依赖静态文件服务器（serve.sh 在没有 python3 时使用）。
 * 用法: node scripts/static-server.cjs [port]
 * 仅绑定 127.0.0.1，根目录固定为 ../web。 */
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');

const port = Number.parseInt(process.argv[2] || process.env.PORT || '8123', 10);
const WEB_DIR = path.resolve(__dirname, '..', 'web');

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
};

const server = http.createServer((req, res) => {
  let url;
  try {
    url = new URL(req.url, 'http://127.0.0.1');
  } catch {
    res.writeHead(400);
    return res.end('bad request');
  }
  let rel = decodeURIComponent(url.pathname.replace(/^\/+/, ''));
  if (rel === '') rel = 'index.html';
  const filePath = path.normalize(path.join(WEB_DIR, rel));
  if (!filePath.startsWith(WEB_DIR + path.sep)) {
    res.writeHead(403);
    return res.end('forbidden');
  }
  fs.readFile(filePath, (err, data) => {
    if (err) {
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
      return res.end(`404 not found: ${rel}`);
    }
    res.writeHead(200, {
      'Content-Type': MIME[path.extname(filePath).toLowerCase()] || 'application/octet-stream',
      'Cache-Control': 'no-store',
    });
    res.end(data);
  });
});

server.listen(port, '127.0.0.1', () => {
  console.log(`静态服务已启动: http://127.0.0.1:${port}/index.html`);
  console.log(`根目录: ${WEB_DIR}`);
  console.log('Ctrl-C 停止。');
});

process.on('SIGINT', () => server.close(() => process.exit(0)));
process.on('SIGTERM', () => server.close(() => process.exit(0)));
