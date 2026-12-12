#!/usr/bin/env node
/*
 * 零依赖本地静态文件服务器（仅绑定 127.0.0.1，仅服务本工作区）。
 * 用法：node scripts/serve.mjs [port] [host]
 * 默认：http://127.0.0.1:8123/
 */
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
export const ROOT = path.resolve(__dirname, '..');

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.htm': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.md': 'text/markdown; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.ico': 'image/x-icon',
  '.txt': 'text/plain; charset=utf-8'
};

function safeResolve(urlPathname) {
  const decoded = decodeURIComponent(urlPathname.split('?')[0]);
  const requested = path.normalize(path.join(ROOT, decoded));
  if (requested !== ROOT && !requested.startsWith(ROOT + path.sep)) return null;
  return requested;
}

export function createServer() {
  return http.createServer((req, res) => {
    try {
      const url = new URL(req.url, 'http://127.0.0.1');
      let filePath = safeResolve(url.pathname);
      if (!filePath) {
        res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('403 Forbidden');
        return;
      }
      fs.stat(filePath, (err, stat) => {
        if (err || !stat.isFile()) {
          // 目录 -> index.html
          if (!err && stat.isDirectory()) {
            filePath = path.join(filePath, 'index.html');
          } else {
            res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
            res.end('404 Not Found: ' + url.pathname);
            return;
          }
        }
        fs.readFile(filePath, (readErr, data) => {
          if (readErr) {
            res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
            res.end('404 Not Found');
            return;
          }
          const ext = path.extname(filePath).toLowerCase();
          res.writeHead(200, {
            'Content-Type': MIME[ext] || 'application/octet-stream',
            'Cache-Control': 'no-store'
          });
          res.end(data);
        });
      });
    } catch (e) {
      res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('500 Internal Server Error: ' + e.message);
    }
  });
}

function isMainModule() {
  const invoked = process.argv[1] ? path.resolve(process.argv[1]) : '';
  return invoked === fileURLToPath(import.meta.url) ||
    import.meta.url === pathToFileURL(process.argv[1] || '').href;
}

if (isMainModule()) {
  const port = Number(process.env.PORT || process.argv[2] || 8123);
  const host = process.env.HOST || process.argv[3] || '127.0.0.1';
  const server = createServer();
  server.on('error', (err) => {
    if (err.code === 'EADDRINUSE') {
      console.error(`端口 ${port} 已被占用：请先关闭旧服务，或用 PORT=xxxx node scripts/serve.mjs`);
    } else {
      console.error('服务器启动失败：', err);
    }
    process.exit(1);
  });
  server.listen(port, host, () => {
    console.log(`复写纸样例静态服务已启动：http://${host}:${port}/  (根目录 ${ROOT})`);
    console.log('按 Ctrl+C 停止。');
  });
}
