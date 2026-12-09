/**
 * 零依赖本地静态文件服务器（仅绑定 127.0.0.1，仅供本机核验）。
 * 被 scripts/serve.mjs 与 tests/e2e/run-e2e.mjs 共同复用。
 */

import http from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { join, normalize, extname, resolve } from 'node:path';

export const MIME_TYPES = Object.freeze({
  '.html': 'text/html; charset=utf-8',
  '.htm': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.ico': 'image/x-icon',
  '.webp': 'image/webp',
  '.map': 'application/json; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8',
});

/**
 * 启动静态服务器。
 * @param {string} root 站点根目录
 * @param {number} [port=0] 0 表示由操作系统分配空闲端口
 * @returns {Promise<{server:http.Server, port:number, baseUrl:string}>}
 */
export function startStaticServer(root, port = 0) {
  const rootResolved = resolve(root);

  const server = http.createServer(async (req, res) => {
    // 只接受本机回环地址（防御性：即使端口被其他进程访问也不提供跨机服务）。
    const addr = req.socket.localAddress;
    if (addr && addr !== '127.0.0.1' && addr !== '::1' && addr !== '::ffff:127.0.0.1') {
      res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('Forbidden: loopback only');
      return;
    }

    try {
      const url = new URL(req.url || '/', 'http://127.0.0.1');
      let pathname = decodeURIComponent(url.pathname);
      if (pathname === '/') pathname = '/index.html';

      const filePath = normalize(join(rootResolved, pathname));
      if (filePath !== rootResolved && !filePath.startsWith(rootResolved + '/')) {
        res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('403 Forbidden');
        return;
      }

      const info = await stat(filePath).catch(() => null);
      if (!info) {
        res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end(`404 Not Found: ${pathname}`);
        return;
      }

      let target = filePath;
      if (info.isDirectory()) {
        target = join(filePath, 'index.html');
        const idxInfo = await stat(target).catch(() => null);
        if (!idxInfo) {
          res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
          res.end(`404 Directory index missing: ${pathname}`);
          return;
        }
      }

      const data = await readFile(target);
      const type = MIME_TYPES[extname(target).toLowerCase()] ?? 'application/octet-stream';
      res.writeHead(200, {
        'Content-Type': type,
        'Cache-Control': 'no-store',
        'X-Content-Type-Options': 'nosniff',
      });
      res.end(data);
    } catch (err) {
      res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end(`500 Internal Error: ${String(err?.message ?? err)}`);
    }
  });

  return new Promise((resolvePromise, reject) => {
    server.once('error', reject);
    server.listen(port, '127.0.0.1', () => {
      const actualPort = server.address().port;
      resolvePromise({ server, port: actualPort, baseUrl: `http://127.0.0.1:${actualPort}` });
    });
  });
}
