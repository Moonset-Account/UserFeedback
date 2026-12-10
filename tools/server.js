// Minimal static HTTP server for localhost only.
// Serves the workspace over HTTP so the browser entry point (index.html)
// can run with module scripts. No external network access, no upload.
//
// Listenable as a script (`node tools/server.js`) or importable:
//   const { createStaticServer } = await import('./server.js');
//   createStaticServer().listen(0, '127.0.0.1');

import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { extname, join, normalize, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export const ROOT = resolve(fileURLToPath(new URL('..', import.meta.url)));
export const HOST = '127.0.0.1';
export const DEFAULT_PORT = Number(process.env.PORT || 8642);

const TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
};

export function createStaticServer(root = ROOT) {
  return createServer(async (req, res) => {
    try {
      const url = new URL(req.url, `http://${HOST}`);
      if (url.pathname === '/healthz') {
        res.writeHead(200, { 'content-type': 'text/plain' });
        res.end('ok');
        return;
      }
      const rel = url.pathname === '/' ? 'index.html' : url.pathname.replace(/^\/+/, '');
      const full = join(root, normalize(rel));
      if (!full.startsWith(root)) {
        res.writeHead(403, { 'content-type': 'text/plain' }).end('forbidden');
        return;
      }
      const info = await stat(full).catch(() => null);
      if (!info || !info.isFile()) {
        res.writeHead(404, { 'content-type': 'text/plain' }).end('not found');
        return;
      }
      const body = await readFile(full);
      res.writeHead(200, {
        'content-type': TYPES[extname(full)] || 'application/octet-stream',
        'cache-control': 'no-store',
      });
      res.end(body);
    } catch (err) {
      res.writeHead(500, { 'content-type': 'text/plain' }).end(String(err));
    }
  });
}

// Run only when executed directly, not when imported by tests.
if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  createStaticServer().listen(DEFAULT_PORT, HOST, () => {
    console.log(`serving ${ROOT}`);
    console.log(`open http://${HOST}:${DEFAULT_PORT}/`);
    console.log(`self-test: http://${HOST}:${DEFAULT_PORT}/tests/selftest.html`);
  });
}
