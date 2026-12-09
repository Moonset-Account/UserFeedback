/*
 * 静态服务工厂（仅 Node 内置模块）。
 * 每次请求的路径与响应字节记录在 hits 中，供测试核对“传输为零 / 回访不下载”等约束。
 */
import { readFile } from 'node:fs/promises';
import { extname, join, normalize, resolve, sep } from 'node:path';

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.css': 'text/css; charset=utf-8'
};

export function createStaticApp(rootDir) {
  const root = resolve(rootDir);
  const hits = [];

  async function handler(req, res) {
    try {
      const pathname = decodeURIComponent(new URL(req.url, 'http://localhost').pathname);
      const safe = normalize(pathname).replace(/^([/\\.])+/, '');
      const filePath = join(root, safe || 'index.html');
      if (!filePath.startsWith(root + sep) && filePath !== root) {
        res.writeHead(403).end('forbidden');
        return;
      }
      const body = await readFile(filePath);
      hits.push({ path: pathname, bytes: body.length, method: req.method });
      res.writeHead(200, {
        'Content-Type': MIME[extname(filePath)] || 'application/octet-stream',
        'Content-Length': body.length,
        'Cache-Control': 'no-store',
        'X-Content-Type-Options': 'nosniff'
      });
      res.end(body);
    } catch (e) {
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' }).end('not-found');
    }
  }

  return { handler, hits, root };
}
