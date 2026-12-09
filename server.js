#!/usr/bin/env node
'use strict';
/*
 * 段标媒介标本页 —— 零依赖本地静态服务器（Node 内置模块）。
 * 用法：node server.js            （默认 127.0.0.1:8000）
 *       PORT=8080 node server.js
 * 仅监听回环地址，根目录为本文件所在的工作区，禁止路径穿越。
 * 测试套件会以端口 0 在进程内调用 createServer()。
 */
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');

const ROOT = __dirname;

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.htm': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
  '.txt': 'text/plain; charset=utf-8',
  '.md': 'text/markdown; charset=utf-8',
};

function createServer(root) {
  const siteRoot = path.resolve(root || ROOT);
  return http.createServer((req, res) => {
    if (req.method !== 'GET' && req.method !== 'HEAD') {
      res.writeHead(405, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('Method Not Allowed');
      return;
    }

    let pathname;
    try {
      pathname = new URL(req.url || '/', 'http://127.0.0.1').pathname;
    } catch {
      res.writeHead(400, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('Bad Request');
      return;
    }

    let rel = decodeURIComponent(pathname).replace(/^\/+/, '');
    if (rel === '') {
      rel = 'index.html';
    }

    const filePath = path.resolve(siteRoot, rel);
    if (filePath !== siteRoot && !filePath.startsWith(siteRoot + path.sep)) {
      res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('Forbidden');
      return;
    }

    fs.stat(filePath, (statErr, stat) => {
      if (statErr || !stat.isFile()) {
        res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('Not Found: ' + pathname);
        return;
      }
      const ext = path.extname(filePath).toLowerCase();
      res.writeHead(200, {
        'Content-Type': MIME[ext] || 'application/octet-stream',
        'Content-Length': stat.size,
        'Cache-Control': 'no-store',
        'X-Content-Type-Options': 'nosniff',
      });
      if (req.method === 'HEAD') {
        res.end();
        return;
      }
      const stream = fs.createReadStream(filePath);
      stream.on('error', () => {
        try { res.destroy(); } catch { /* noop */ }
      });
      stream.pipe(res);
    });
  });
}

function startServer(port, host) {
  return new Promise((resolve, reject) => {
    const server = createServer(ROOT);
    server.once('error', reject);
    server.listen(port || 0, host || '127.0.0.1', () => resolve(server));
  });
}

if (require.main === module) {
  const port = Number(process.env.PORT) || 8000;
  const host = process.env.HOST || '127.0.0.1';
  startServer(port, host)
    .then((server) => {
      const actual = server.address().port;
      console.log('段标媒介标本页静态服务已启动（仅回环）');
      console.log('  主入口（30 段标）: http://' + host + ':' + actual + '/');
      console.log('  边界 24:           http://' + host + ':' + actual + '/examples/segments-24.html');
      console.log('  边界 37:           http://' + host + ':' + actual + '/examples/segments-37.html');
      console.log('  按 Ctrl+C 停止');
      const shutdown = () => { server.close(() => process.exit(0)); };
      process.on('SIGINT', shutdown);
      process.on('SIGTERM', shutdown);
    })
    .catch((err) => {
      console.error('服务器启动失败:', err.message);
      process.exit(1);
    });
}

module.exports = { createServer, startServer, ROOT };
