#!/usr/bin/env node
// 零依赖本地静态服务器：把 web/ 作为根目录提供浏览器入口。
//   node tools/serve.mjs [port]      默认端口 8123（也可用 PORT 环境变量）
// 然后打开 http://127.0.0.1:8123/index.html
import http from 'node:http';
import { readFile } from 'node:fs/promises';
import { dirname, extname, normalize, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..', 'web');
const port = Number(process.argv[2] ?? process.env.PORT ?? 8123);
const host = process.env.HOST ?? '127.0.0.1';

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon'
};

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url ?? '/', `http://${host}`);
  let pathname = decodeURIComponent(url.pathname);
  if (pathname === '/') pathname = '/index.html';

  const rel = normalize(pathname.replace(/^\/+/, ''));
  const filePath = resolve(root, rel);
  if (!filePath.startsWith(root + '/') && filePath !== root) {
    res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
    res.end('403 Forbidden');
    return;
  }

  try {
    const data = await readFile(filePath);
    res.writeHead(200, {
      'Content-Type': MIME[extname(filePath)] ?? 'application/octet-stream',
      'Content-Length': data.length,
      'Cache-Control': 'no-store'
    });
    res.end(data);
    console.log(`${req.method} ${pathname} -> 200 ${data.length} B`);
  } catch {
    res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
    res.end(`404 Not Found: ${pathname}`);
    console.log(`${req.method} ${pathname} -> 404`);
  }
});

server.listen(port, host, () => {
  console.log('');
  console.log('  展馆法语 i18n 核验台已启动（仅本机回环）');
  console.log(`  入口：http://${host}:${port}/index.html`);
  console.log(`  根目录：${root}`);
  console.log('  按 Ctrl+C 停止。');
  console.log('');
});

const shutdown = () => server.close(() => process.exit(0));
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
