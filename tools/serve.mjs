#!/usr/bin/env node
/**
 * tools/serve.mjs — 零依赖本地静态服务器（仅绑定 127.0.0.1，不访问任何外部地址）
 * 用法：node tools/serve.mjs [端口，默认 8123]
 * 所有请求路径会打印到终端，便于人工核验 /internal/* 请求数为零。
 */
import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { join, normalize, extname } from 'node:path';
import { dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const port = Number(process.argv[2]) || 8123;
const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.txt': 'text/plain; charset=utf-8',
};

const server = createServer(async (req, res) => {
  const urlPath = decodeURIComponent(new URL(req.url, 'http://127.0.0.1').pathname);
  const rel = normalize(urlPath).replace(/^(\.\.[/\\])+/, '');
  const filePath = join(root, urlPath === '/' ? 'index.html' : rel);
  console.log(`${new Date().toISOString()}  ${req.method} ${urlPath}`);
  try {
    const s = await stat(filePath);
    if (s.isDirectory()) throw new Error('dir');
    const body = await readFile(filePath);
    res.writeHead(200, { 'Content-Type': MIME[extname(filePath)] || 'application/octet-stream' });
    res.end(body);
  } catch {
    res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
    res.end('404 Not Found (local synthetic server)');
  }
});

server.listen(port, '127.0.0.1', () => {
  console.log(`本地静态服务: http://127.0.0.1:${port}/  （Ctrl-C 停止）`);
  console.log(`浏览器入口  : http://127.0.0.1:${port}/index.html`);
  console.log(`测试入口    : http://127.0.0.1:${port}/tests/browser/runner.html`);
});
