// scripts/serve.mjs
// 零依赖本地 HTTP 静态服务，仅绑定 127.0.0.1，根目录为仓库根。
// 用法：node scripts/serve.mjs [port] [--root .]
// 也可作为模块被 tests/browser-check.mjs 导入以启动临时端口。

import http from 'node:http';
import { createReadStream, stat } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
export const DEFAULT_ROOT = path.resolve(__dirname, '..');

const MIME = new Map([
  ['.html', 'text/html; charset=utf-8'],
  ['.htm', 'text/html; charset=utf-8'],
  ['.js', 'text/javascript; charset=utf-8'],
  ['.mjs', 'text/javascript; charset=utf-8'],
  ['.css', 'text/css; charset=utf-8'],
  ['.json', 'application/json; charset=utf-8'],
  ['.svg', 'image/svg+xml'],
  ['.png', 'image/png'],
  ['.jpg', 'image/jpeg'],
  ['.jpeg', 'image/jpeg'],
  ['.gif', 'image/gif'],
  ['.webp', 'image/webp'],
  ['.ico', 'image/x-icon'],
  ['.md', 'text/markdown; charset=utf-8'],
  ['.txt', 'text/plain; charset=utf-8'],
  ['.xml', 'application/xml; charset=utf-8'],
]);

export function createStaticHandler(root = DEFAULT_ROOT) {
  const resolvedRoot = path.resolve(root);
  return function handler(req, res) {
    try {
      const url = new URL(req.url || '/', 'http://127.0.0.1');
      let pathname = decodeURIComponent(url.pathname);
      // 防路径穿越：解析后必须仍在 root 内。
      let filePath = path.normalize(path.join(resolvedRoot, pathname));
      if (!filePath.startsWith(resolvedRoot + path.sep) && filePath !== resolvedRoot) {
        res.writeHead(403, { 'content-type': 'text/plain; charset=utf-8' });
        res.end('403 Forbidden');
        return;
      }
      stat(filePath, (err, st) => {
        if (err) {
          res.writeHead(404, { 'content-type': 'text/plain; charset=utf-8' });
          res.end('404 Not Found');
          return;
        }
        if (st.isDirectory()) {
          filePath = path.join(filePath, 'index.html');
          stat(filePath, (err2, st2) => {
            if (err2 || !st2.isFile()) {
              res.writeHead(404, { 'content-type': 'text/plain; charset=utf-8' });
              res.end('404 Not Found');
              return;
            }
            serveFile(filePath, res);
          });
          return;
        }
        if (!st.isFile()) {
          res.writeHead(404, { 'content-type': 'text/plain; charset=utf-8' });
          res.end('404 Not Found');
          return;
        }
        serveFile(filePath, res);
      });
    } catch (err) {
      res.writeHead(400, { 'content-type': 'text/plain; charset=utf-8' });
      res.end(`400 Bad Request: ${err.message}`);
    }
  };

  function serveFile(filePath, res) {
    const ext = path.extname(filePath).toLowerCase();
    res.writeHead(200, {
      'content-type': MIME.get(ext) || 'application/octet-stream',
      'cache-control': 'no-store',
    });
    createReadStream(filePath).on('error', () => {
      if (!res.headersSent) res.writeHead(500);
      res.end('500 Internal Server Error');
    }).pipe(res);
  }
}

export function startServer({ port = 8123, host = '127.0.0.1', root = DEFAULT_ROOT } = {}) {
  const server = http.createServer(createStaticHandler(root));
  return new Promise((resolve, reject) => {
    server.on('error', reject);
    server.listen(port, host, () => {
      const address = server.address();
      resolve({
        server,
        port: typeof address === 'object' && address ? address.port : port,
        host,
        url: `http://${host}:${typeof address === 'object' && address ? address.port : port}/`,
        close: () => new Promise((closeResolve) => server.close(() => closeResolve())),
      });
    });
  });
}

// 直接运行时启动 CLI。
const invokedPath = process.argv[1] ? path.resolve(process.argv[1]) : '';
if (invokedPath === fileURLToPath(import.meta.url)) {
  const portArg = Number(process.argv[2] || process.env.PORT || 8123);
  const rootIndex = process.argv.indexOf('--root');
  const root = rootIndex !== -1 ? path.resolve(process.argv[rootIndex + 1]) : DEFAULT_ROOT;
  startServer({ port: Number.isFinite(portArg) ? portArg : 8123, root })
    .then(({ url, port }) => {
      console.log(`[serve] 静态服务已启动：${url}`);
      console.log(`[serve] 根目录：${root}`);
      console.log('[serve] 浏览器入口：index.html（Ctrl+C 停止）');
      if (port === 0) console.log('[serve] 注意：使用了随机端口');
    })
    .catch((err) => {
      console.error('[serve] 启动失败：', err.message);
      process.exit(1);
    });
}
