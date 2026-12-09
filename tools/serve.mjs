#!/usr/bin/env node
/*
 * serve.mjs —— 本机静态服务（仅 127.0.0.1，无外网请求，无第三方依赖）
 *
 * 用法：node tools/serve.mjs [端口]
 * 打开：http://127.0.0.1:PORT/index.html （主校样页）
 *       http://127.0.0.1:PORT/side.html  （副页）
 *       http://127.0.0.1:PORT/tests/browser-check.html （浏览器端自动校验）
 */

import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const PORT = Number(process.argv[2] ?? 8787);
const HOST = '127.0.0.1';

const TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
};

const server = http.createServer((req, res) => {
  let pathname;
  try {
    pathname = decodeURIComponent(new URL(req.url, 'http://127.0.0.1').pathname);
  } catch {
    res.writeHead(400).end('bad request');
    return;
  }
  if (pathname === '/' || pathname === '') pathname = '/index.html';

  if (pathname.split('/').some((seg) => seg === '..')) {
    res.writeHead(403, { 'content-type': 'text/plain; charset=utf-8' }).end('forbidden');
    return;
  }

  const target = path.join(ROOT, path.normalize(pathname));
  if (!target.startsWith(ROOT + path.sep) && target !== ROOT) {
    res.writeHead(403, { 'content-type': 'text/plain; charset=utf-8' }).end('forbidden');
    return;
  }

  fs.readFile(target, (err, data) => {
    if (err) {
      res.writeHead(404, { 'content-type': 'text/plain; charset=utf-8' }).end('not found');
      return;
    }
    res.writeHead(200, {
      'content-type': TYPES[path.extname(target).toLowerCase()] || 'application/octet-stream',
      'cache-control': 'no-store',
    });
    res.end(data);
  });
});

server.listen(PORT, HOST, () => {
  const actual = server.address().port;
  const base = `http://${HOST}:${actual}`;
  console.log(`服务已启动：${base}`);
  console.log(`  主校样页  ${base}/index.html`);
  console.log(`  副页      ${base}/side.html`);
  console.log(`  自动校验  ${base}/tests/browser-check.html`);
});
