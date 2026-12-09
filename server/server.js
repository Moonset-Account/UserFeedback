#!/usr/bin/env node
/*
 * 本地静态服务器（仅绑定 127.0.0.1，不访问任何外部地址）
 * - 提供 site/ 目录静态内容
 * - 可给键盘模块注入可配置传输延迟，模拟“键盘模块尚未到达”的冷启动窗口
 * - 统计 /keyboard-module.js 的请求次数与响应正文总字节
 */
const http = require('http');
const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..', 'site');
const PORT = Number(process.env.PORT || 8123);
const HOST = '127.0.0.1';
const DEFAULT_MODULE_DELAY_MS = Number(process.env.MODULE_DELAY_MS || 800);

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
};

const stats = {
  moduleRequests: 0,
  moduleBodyBytesTotal: 0,
  moduleBodyBytesPerRequest: [],
};

function sendJson(res, code, obj) {
  const body = JSON.stringify(obj, null, 2);
  res.writeHead(code, { 'content-type': 'application/json; charset=utf-8' });
  res.end(body);
}

const server = http.createServer((req, res) => {
  const url = new URL(req.url, `http://${HOST}`);
  if (req.method !== 'GET') {
    sendJson(res, 405, { error: 'method not allowed' });
    return;
  }

  if (url.pathname === '/__stats') {
    sendJson(res, 200, { ...stats, moduleBudgetBytes: 2048 });
    return;
  }
  if (url.pathname === '/__reset') {
    stats.moduleRequests = 0;
    stats.moduleBodyBytesTotal = 0;
    stats.moduleBodyBytesPerRequest = [];
    sendJson(res, 200, { ok: true });
    return;
  }

  let rel = decodeURIComponent(url.pathname);
  if (rel === '/') rel = '/index.html';

  // 防路径穿越
  const filePath = path.normalize(path.join(ROOT, rel));
  if (!filePath.startsWith(ROOT + path.sep) && filePath !== ROOT) {
    sendJson(res, 403, { error: 'forbidden' });
    return;
  }

  fs.readFile(filePath, (err, data) => {
    if (err) {
      sendJson(res, 404, { error: 'not found', path: rel });
      return;
    }

    const headers = {
      'content-type': MIME[path.extname(filePath)] || 'application/octet-stream',
      'content-length': data.length,
      // 测试要求诚实计量冷启动传输：禁用缓存，确保每次都是真实正文传输
      'cache-control': 'no-store',
    };

    const isModule = url.pathname === '/keyboard-module.js';
    if (isModule) {
      const delay = url.searchParams.has('bug')
        ? 0
        : Number(url.searchParams.get('delay') ?? DEFAULT_MODULE_DELAY_MS);
      stats.moduleRequests += 1;
      stats.moduleBodyBytesTotal += data.length;
      stats.moduleBodyBytesPerRequest.push(data.length);
      setTimeout(() => {
        res.writeHead(200, headers);
        res.end(data);
      }, Math.max(0, delay));
    } else {
      res.writeHead(200, headers);
      res.end(data);
    }
  });
});

server.listen(PORT, HOST, () => {
  console.log(`static server on http://${HOST}:${PORT}/ (module delay ${DEFAULT_MODULE_DELAY_MS}ms)`);
});

function shutdown() {
  server.close(() => process.exit(0));
}
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
