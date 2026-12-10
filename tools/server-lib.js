/* 可复用的静态服务器库：测试与 make serve 共用同一实现。 */
import http from 'node:http';
import { readFile } from 'node:fs/promises';
import { extname, join, normalize, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(fileURLToPath(new URL('..', import.meta.url)));

const TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
};

/* 白名单：只提供页面真正需要的三个前端文件。 */
const ALLOWED = new Set(['/index.html', '/app.js', '/styles.css']);

export async function createServer({ port = 0, root = ROOT } = {}) {
  const server = http.createServer(async (req, res) => {
    try {
      const url = new URL(req.url, 'http://127.0.0.1');
      let rel = decodeURIComponent(url.pathname);
      if (rel === '/' || rel === '') rel = '/index.html';
      const abs = normalize(join(root, rel));
      // 白名单优先：任何不在清单内的路径（测试、工具、.git、package.json）一律 404。
      if (!ALLOWED.has(rel) || !abs.startsWith(root + '/')) {
        res.writeHead(404, { 'content-type': 'text/plain; charset=utf-8' });
        res.end('not found');
        return;
      }
      const body = await readFile(abs);
      res.writeHead(200, {
        'content-type': TYPES[extname(abs)] || 'application/octet-stream',
        'cache-control': 'no-store',
        'x-content-type-options': 'nosniff',
      });
      res.end(body);
    } catch (err) {
      res.writeHead(err && err.code === 'ENOENT' ? 404 : 500, {
        'content-type': 'text/plain; charset=utf-8',
      });
      res.end(err && err.code === 'ENOENT' ? 'not found' : 'server error');
    }
  });

  await new Promise((resolveP, reject) => {
    server.once('error', reject);
    server.listen(port, '127.0.0.1', resolveP);
  });
  const actual = server.address().port;
  return {
    port: actual,
    origin: `http://127.0.0.1:${actual}`,
    server,
    close() {
      return new Promise((r) => server.close(r));
    },
  };
}
