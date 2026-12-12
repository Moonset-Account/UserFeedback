#!/usr/bin/env node
/* 零依赖本地静态服务：node scripts/serve.cjs [port] [--root dir]
 * 默认服务 workspace 根目录于 http://127.0.0.1:8123 ，仅绑定回环地址。 */
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');

const args = process.argv.slice(2);
let port = 8123;
let root = path.resolve(__dirname, '..');
for (let i = 0; i < args.length; i++) {
  if (args[i] === '--root' && args[i + 1]) { root = path.resolve(args[++i]); }
  else if (/^\d+$/.test(args[i])) { port = Number(args[i]); }
}

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.md': 'text/markdown; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon'
};

const server = http.createServer((req, res) => {
  let pathname;
  try { pathname = new URL(req.url, 'http://127.0.0.1').pathname; }
  catch { res.writeHead(400); return res.end('bad request'); }
  if (pathname === '/') pathname = '/index.html';
  const filePath = path.normalize(path.join(root, decodeURIComponent(pathname)));
  const rel = path.relative(root, filePath);
  if (rel.startsWith('..') || path.isAbsolute(rel)) {
    res.writeHead(403); return res.end('forbidden');
  }
  fs.readFile(filePath, (err, data) => {
    if (err) {
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
      return res.end('404 not found: ' + pathname);
    }
    res.writeHead(200, {
      'Content-Type': MIME[path.extname(filePath)] || 'application/octet-stream',
      'Cache-Control': 'no-store'
    });
    res.end(data);
  });
});

server.listen(port, '127.0.0.1', () => {
  console.log('静态服务已启动（仅 localhost）:');
  console.log('  应用入口:   http://127.0.0.1:' + port + '/index.html');
  console.log('  样例自动跑: http://127.0.0.1:' + port + '/index.html?sample=1');
  console.log('  测试套件:   http://127.0.0.1:' + port + '/tests/tests.html');
  console.log('根目录: ' + root);
  console.log('按 Ctrl+C 停止。');
});

function shutdown() { server.close(() => process.exit(0)); }
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
