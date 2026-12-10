/**
 * tools/serve.mjs — tiny dependency-free static file server for the workspace.
 * Usage: node tools/serve.mjs [port] [rootDir]
 * Defaults: port 8123, root = workspace root (parent of tools/).
 *
 * Serves only files inside root (path-traversal guarded) with correct JS MIME
 * types so <script type="module"> and .mjs imports execute.
 */

import http from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { dirname, extname, join, normalize, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const defaultRoot = resolve(here, '..');
const port = Number(process.argv[2] ?? process.env.PORT ?? 8123);
const root = resolve(process.argv[3] ?? defaultRoot);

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
  ['.txt', 'text/plain; charset=utf-8'],
  ['.md', 'text/markdown; charset=utf-8'],
  ['.map', 'application/json; charset=utf-8'],
]);

function send(res, status, body, headers = {}) {
  res.writeHead(status, { 'Cache-Control': 'no-store', ...headers });
  res.end(body);
}

const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, `http://${req.headers.host ?? 'localhost'}`);
    let pathname = decodeURIComponent(url.pathname);
    if (pathname === '/') pathname = '/index.html';
    const filePath = normalize(join(root, pathname));
    if (!filePath.startsWith(root + '/') && filePath !== root) {
      send(res, 403, 'Forbidden');
      return;
    }
    const info = await stat(filePath);
    if (info.isDirectory()) {
      send(res, 404, 'Not a file');
      return;
    }
    const data = await readFile(filePath);
    const type = MIME.get(extname(filePath).toLowerCase()) ?? 'application/octet-stream';
    send(res, 200, data, { 'Content-Type': type, 'Content-Length': String(data.length) });
  } catch (err) {
    if (err && err.code === 'ENOENT') send(res, 404, 'Not found');
    else {
      console.error('serve error:', err);
      send(res, 500, 'Internal server error');
    }
  }
});

server.listen(port, '127.0.0.1', () => {
  console.log(`Static server: http://127.0.0.1:${port}/  (root ${root})`);
});

const shutdown = () => server.close(() => process.exit(0));
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
