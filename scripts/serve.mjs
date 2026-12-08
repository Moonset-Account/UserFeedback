// scripts/serve.mjs — 零依赖本地静态服务器（仅监听 127.0.0.1）。
// 用法：node scripts/serve.mjs [port]   或   npm run serve -- 8123
// 也可以用 Python：python3 -m http.server 8123 --bind 127.0.0.1
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
export const ROOT = path.resolve(__dirname, '..');
export const DEFAULT_PORT = Number(process.env.PORT || process.argv[2] || 8123);

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8',
  '.md': 'text/markdown; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.ico': 'image/x-icon',
  '.map': 'application/json; charset=utf-8',
};

export function startServer(port = DEFAULT_PORT) {
  const server = http.createServer((req, res) => {
    try {
      const url = new URL(req.url, `http://127.0.0.1:${port}`);
      let pathname = decodeURIComponent(url.pathname);
      if (pathname === '/') {
        res.writeHead(302, { Location: '/web/index.html' });
        res.end();
        return;
      }
      // 防路径穿越：解析后必须仍在 ROOT 内。
      const filePath = path.resolve(ROOT, `.${pathname}`);
      if (filePath !== ROOT && !filePath.startsWith(ROOT + path.sep)) {
        res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('403 Forbidden');
        return;
      }
      fs.stat(filePath, (err, stat) => {
        if (err || !stat.isFile()) {
          res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
          res.end('404 Not Found');
          return;
        }
        const ext = path.extname(filePath).toLowerCase();
        res.writeHead(200, {
          'Content-Type': MIME[ext] || 'application/octet-stream',
          'Cache-Control': 'no-cache',
          'X-Content-Type-Options': 'nosniff',
          'Referrer-Policy': 'no-referrer',
        });
        fs.createReadStream(filePath).pipe(res);
      });
    } catch (err) {
      res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end(`500 Internal Error: ${err.message}`);
    }
  });

  return new Promise((resolve, reject) => {
    server.on('error', reject);
    server.listen(port, '127.0.0.1', () => {
      resolve(server);
    });
  });
}

// 直接运行时启动；被 browser-check.mjs 导入时不自动监听。
const invokedDirectly = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (invokedDirectly) {
  startServer().then((server) => {
    const address = server.address();
    console.log(`FDc 诊断卡工作台已启动：http://127.0.0.1:${address.port}/web/index.html`);
    console.log(`自检页：http://127.0.0.1:${address.port}/web/selftest.html`);
    console.log('按 Ctrl+C 停止。仅监听本机回环地址。');
  }).catch((err) => {
    console.error('服务器启动失败：', err.message);
    process.exit(1);
  });
}
