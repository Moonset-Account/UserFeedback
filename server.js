'use strict';

// 零依赖静态服务器：只服务本目录下的静态文件，只监听 127.0.0.1。
// 用法：node server.js [port]

const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');

const ROOT = __dirname;
const PORT = Number(process.argv[2] || process.env.PORT || 8130);
const HOST = '127.0.0.1';

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
  '.txt': 'text/plain; charset=utf-8',
  '.md': 'text/plain; charset=utf-8',
};

function resolvePathname(url) {
  let pathname;
  try { pathname = decodeURIComponent(new URL(url, 'http://x').pathname); }
  catch (e) { return null; }
  if (pathname === '/' || pathname === '') pathname = '/index.html';
  if (!pathname.startsWith('/')) return null;
  const segments = pathname.split('/').slice(1);
  if (segments.some((s) => s.includes('/') || s === '..' || s === '.')) return null;
  return path.join(ROOT, ...segments);
}

function send(res, status, body, headers = {}) {
  res.writeHead(status, { 'content-type': 'text/plain; charset=utf-8', 'cache-control': 'no-store', ...headers });
  res.end(body);
}

function createServer() {
  return http.createServer((req, res) => {
    if (req.method !== 'GET' && req.method !== 'HEAD') {
      return send(res, 405, 'Method Not Allowed', { allow: 'GET, HEAD' });
    }
    const filePath = resolvePathname(req.url || '/');
    if (!filePath) return send(res, 404, 'Not Found');
    fs.stat(filePath, (err, stat) => {
      if (err || !stat.isFile()) return send(res, 404, 'Not Found');
      const ext = path.extname(filePath).toLowerCase();
      const type = MIME[ext] || 'application/octet-stream';
      res.writeHead(200, {
        'content-type': type,
        'content-length': stat.size,
        'cache-control': 'no-store',
      });
      if (req.method === 'HEAD') return res.end();
      fs.createReadStream(filePath).pipe(res);
    });
  });
}

function start(port = PORT) {
  const server = createServer();
  return new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(port, HOST, () => {
      server.removeListener('error', reject);
      const actual = server.address().port;
      resolve({ server, port: actual, url: `http://${HOST}:${actual}/` });
    });
  });
}

module.exports = { createServer, start, PORT, HOST };

if (require.main === module) {
  start().then(({ url }) => {
    console.log(`回放页已启动：${url}`);
    console.log('按 Ctrl+C 停止。');
  }).catch((err) => {
    console.error('启动失败：' + err.message);
    process.exit(1);
  });
}
