#!/usr/bin/env node
/* ============================================================
 * 晨钟日报 · 本地静态服务（零依赖，Node >= 18）
 * 用法：node serve.mjs [port]   （默认 127.0.0.1:8000）
 * 也可：PORT=8123 node serve.mjs
 *
 * - 只监听 127.0.0.1，只服务本工作区文件；
 * - /assets/* 带 immutable 长缓存与 ETag/Last-Modified，
 *   折回窄栏时命中缓存或 304，不产生第二份完整封面正文；
 * - 可被 tests/verify.mjs 以 startServer() 方式在随机端口启动。
 * ============================================================ */
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const ROOT = path.dirname(fileURLToPath(import.meta.url));

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.htm': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.cjs': 'text/javascript; charset=utf-8',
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
  '.map': 'application/json; charset=utf-8'
};

function isInsideRoot(filePath) {
  const rel = path.relative(ROOT, filePath);
  return rel === '' || (!rel.startsWith('..') && !path.isAbsolute(rel));
}

function sendFile(req, res, filePath, onResponse) {
  const report = (status, bytes) => {
    try { onResponse && onResponse({ pathname: filePath, status, bytes }); } catch { /* 统计钩子不得影响服务 */ }
  };
  fs.stat(filePath, (err, stat) => {
    if (err || !stat.isFile()) {
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('404 Not Found: ' + path.basename(filePath));
      report(404, 0);
      return;
    }

    const ext = path.extname(filePath).toLowerCase();
    const type = MIME[ext] || 'application/octet-stream';
    const etag = '"' + Buffer.from(stat.size + '-' + Math.round(stat.mtimeMs)).toString('hex') + '"';
    const lastModified = stat.mtime.toUTCString();
    const since = req.headers['if-modified-since'];
    const noneMatch = req.headers['if-none-match'];

    if ((noneMatch && noneMatch === etag) ||
        (since && Math.floor(new Date(since).getTime() / 1000) >= Math.floor(stat.mtimeMs / 1000))) {
      res.writeHead(304, { ETag: etag, 'Last-Modified': lastModified, 'Cache-Control': 'public, max-age=31536000, immutable' });
      res.end();
      report(304, 0);
      return;
    }

    const cacheControl = filePath.includes(path.sep + 'assets' + path.sep)
      ? 'public, max-age=31536000, immutable'
      : 'public, max-age=60';

    const headers = {
      'Content-Type': type,
      'Content-Length': stat.size,
      'Last-Modified': lastModified,
      ETag: etag,
      'Cache-Control': cacheControl,
      'X-Content-Type-Options': 'nosniff'
    };

    res.writeHead(200, headers);
    report(200, stat.size);
    if (req.method === 'HEAD') {
      res.end();
      return;
    }
    const stream = fs.createReadStream(filePath);
    stream.on('error', () => {
      if (!res.headersSent) res.writeHead(500);
      res.end('500 Internal Server Error');
    });
    stream.pipe(res);
  });
}

export function startServer(options = {}) {
  const root = options.root || ROOT;
  const host = options.host || '127.0.0.1';
  const port = Number(options.port ?? process.env.PORT ?? 8000);
  const onResponse = typeof options.onResponse === 'function' ? options.onResponse : () => {};

  const server = http.createServer((req, res) => {
    try {
      const url = new URL(req.url, `http://${host}:${port}`);
      let pathname = decodeURIComponent(url.pathname);
      if (pathname === '/') pathname = '/index.html';

      // 去掉查询串后规范化，并阻止目录穿越
      const filePath = path.normalize(path.join(root, pathname));
      if (!isInsideRoot(filePath)) {
        res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('403 Forbidden');
        return;
      }

      if (req.method !== 'GET' && req.method !== 'HEAD') {
        res.writeHead(405, { 'Content-Type': 'text/plain; charset=utf-8', Allow: 'GET, HEAD' });
        res.end('405 Method Not Allowed');
        return;
      }

      sendFile(req, res, filePath, onResponse);
    } catch (e) {
      res.writeHead(400, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('400 Bad Request');
    }
  });

  return new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(port, host, () => {
      const address = server.address();
      resolve({
        server,
        host,
        port: typeof address === 'object' && address ? address.port : port,
        url: `http://${host}:${typeof address === 'object' && address ? address.port : port}/`,
        close: () => new Promise((done) => server.close(done))
      });
    });
  });
}

const invokedDirectly = process.argv[1] &&
  import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href;

if (invokedDirectly) {
  const portArg = Number(process.argv[2] || process.env.PORT || 8000);
  startServer({ port: portArg }).then((s) => {
    console.log('');
    console.log('  晨钟日报 · 阅读窗封面核验服务已启动');
    console.log('  入口（浏览器打开）: ' + s.url);
    console.log('  窄栏样例: ' + s.url + '?w=240   或   ' + s.url + '?w=280');
    console.log('  扩张样例: 页面内点击 340 / 380，或拖动右缘握柄越过 300');
    console.log('  按 Ctrl+C 停止服务');
    console.log('');
  }).catch((err) => {
    console.error('服务启动失败：', err.message);
    process.exit(1);
  });
}
