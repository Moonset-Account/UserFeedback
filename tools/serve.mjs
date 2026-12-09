#!/usr/bin/env node
/**
 * 零依赖本地静态服务器（仅服务本工作区，绑定 127.0.0.1）。
 * 用法：node tools/serve.mjs [port]  或  PORT=8080 npm run serve
 * 根入口：http://127.0.0.1:<port>/index.html （修复回放核验台）
 * 公开副本：http://127.0.0.1:<port>/dist/public/index.html
 */
import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { dirname, join, normalize, extname, sep } from 'node:path';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const port = Number(process.env.PORT ?? process.argv[2] ?? 8080);
const host = '127.0.0.1';

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.ico': 'image/x-icon',
  '.txt': 'text/plain; charset=utf-8',
  '.md': 'text/markdown; charset=utf-8',
  '.sh': 'text/x-shellscript; charset=utf-8',
  '.map': 'application/json; charset=utf-8',
};

function send(res, status, body, type) {
  res.writeHead(status, {
    'Content-Type': type ?? 'application/octet-stream',
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
  });
  res.end(body);
}

const server = createServer(async (req, res) => {
  try {
    const url = new URL(req.url ?? '/', `http://${host}:${port}`);
    let pathname = decodeURIComponent(url.pathname);
    if (pathname === '/') pathname = '/index.html';
    // 防路径穿越：规范化后必须仍在 root 内（root 本身或 root + 分隔符）。
    const filePath = normalize(join(root, pathname));
    if (filePath !== root && !filePath.startsWith(root + sep)) {
      send(res, 403, 'Forbidden', 'text/plain; charset=utf-8');
      return;
    }
    const info = await stat(filePath).catch(() => null);
    if (!info) {
      send(res, 404, 'Not Found', 'text/plain; charset=utf-8');
      return;
    }
    const target = info.isDirectory() ? join(filePath, 'index.html') : filePath;
    const data = await readFile(target);
    const type = MIME[extname(target).toLowerCase()] ?? 'application/octet-stream';
    res.writeHead(200, {
      'Content-Type': type,
      'Content-Length': data.length,
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
      'Referrer-Policy': 'no-referrer',
    });
    // HEAD 只返回头（核验台用 HEAD 探测构建产物是否存在）。
    res.end(req.method === 'HEAD' ? undefined : data);
  } catch (err) {
    send(res, 500, `Server error: ${err?.message ?? err}`, 'text/plain; charset=utf-8');
  }
});

server.listen(port, host, () => {
  console.log(`[serve] 工作区根目录: ${root}`);
  console.log(`[serve] 核验台入口  : http://${host}:${port}/`);
  console.log(`[serve] 浏览器测试  : http://${host}:${port}/test/browser-tests.html`);
  console.log(`[serve] 公开副本    : http://${host}:${port}/dist/public/index.html`);
  console.log('[serve] 仅绑定回环地址；Ctrl+C 停止。');
});

for (const sig of ['SIGINT', 'SIGTERM']) {
  process.on(sig, () => server.close(() => process.exit(0)));
}
