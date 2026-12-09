#!/usr/bin/env node
// 零依赖本地静态服务器：只绑定 127.0.0.1，仅服务工作区内文件，不代理任何外部地址。
import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { dirname, join, normalize, extname } from 'node:path';

export const ROOT = normalize(join(dirname(fileURLToPath(import.meta.url)), '..'));

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
};

export function createHandler(root = ROOT) {
  return async function handler(req, res) {
    try {
      const url = new URL(req.url, 'http://127.0.0.1');
      let pathname = decodeURIComponent(url.pathname);
      if (pathname === '/') pathname = '/src/index.html';

      const filePath = normalize(join(root, pathname));
      if (!filePath.startsWith(root)) {
        res.writeHead(403);
        res.end('Forbidden');
        return;
      }

      const info = await stat(filePath).catch(() => null);
      if (!info || !info.isFile()) {
        res.writeHead(404, { 'content-type': 'text/plain; charset=utf-8' });
        res.end('Not Found');
        return;
      }

      const data = await readFile(filePath);
      res.writeHead(200, {
        'content-type': MIME[extname(filePath)] || 'application/octet-stream',
        'content-length': data.length,
        // 缓存策略由页面侧冷访问令牌控制；这里不强制缓存。
        'cache-control': 'no-cache',
      });
      res.end(data);
    } catch (error) {
      res.writeHead(500, { 'content-type': 'text/plain; charset=utf-8' });
      res.end(`Server Error: ${error.message}`);
    }
  };
}

const invokedDirectly =
  process.argv[1] && fileURLToPath(import.meta.url) === normalize(process.argv[1]);

if (invokedDirectly) {
  const port = Number(process.env.PORT) || 8127;
  const host = '127.0.0.1';
  const server = createServer(createHandler());
  server.listen(port, host, () => {
    console.log(`静态服务已启动： http://${host}:${port}/`);
    console.log(`校版页入口：     http://${host}:${port}/src/index.html`);
    console.log(`浏览器测试页：   http://${host}:${port}/tests/browser/harness.html`);
  });
}
