// Zero-dependency static file server for the generated public site.
// The document root is always the public output directory (site/), so the
// synthetic source bundle (data/ with internal 题签/旁批) is never served.

import http from 'node:http';
import { stat, readFile } from 'node:fs/promises';
import { extname, normalize, resolve, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { dirname } from 'node:path';

const MIME = new Map([
  ['.html', 'text/html; charset=utf-8'],
  ['.htm', 'text/html; charset=utf-8'],
  ['.css', 'text/css; charset=utf-8'],
  ['.js', 'text/javascript; charset=utf-8'],
  ['.mjs', 'text/javascript; charset=utf-8'],
  ['.json', 'application/json; charset=utf-8'],
  ['.svg', 'image/svg+xml'],
  ['.png', 'image/png'],
  ['.jpg', 'image/jpeg'],
  ['.jpeg', 'image/jpeg'],
  ['.gif', 'image/gif'],
  ['.ico', 'image/x-icon'],
  ['.txt', 'text/plain; charset=utf-8'],
]);

export function createStaticServer(rootDir) {
  const root = resolve(rootDir);

  const server = http.createServer(async (req, res) => {
    try {
      const requestUrl = new URL(req.url ?? '/', 'http://127.0.0.1');
      let pathname = decodeURIComponent(requestUrl.pathname);
      if (pathname === '/') pathname = '/index.html';

      const filePath = normalize(join(root, pathname));
      // Defense against path traversal / anything outside the public root.
      if (filePath !== root && !filePath.startsWith(root + '/')) {
        res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('403 Forbidden');
        return;
      }

      const info = await stat(filePath);
      let target = filePath;
      if (info.isDirectory()) {
        target = join(filePath, 'index.html');
      }
      const data = await readFile(target);
      res.writeHead(200, {
        'Content-Type': MIME.get(extname(target).toLowerCase()) ?? 'application/octet-stream',
        'Cache-Control': 'no-store',
      });
      res.end(data);
    } catch {
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('404 Not Found');
    }
  });

  return {
    server,
    root,
    listen(port = 0, host = '127.0.0.1') {
      return new Promise((resolveListen, rejectListen) => {
        server.once('error', rejectListen);
        server.listen(port, host, () => {
          const address = server.address();
          resolveListen({ port: typeof address.port === 'number' ? address.port : port, host });
        });
      });
    },
    close() {
      return new Promise((resolveClose) => server.close(() => resolveClose()));
    },
  };
}

// CLI entry: node scripts/serve.mjs [port]
const isMain = process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) {
  const here = dirname(fileURLToPath(import.meta.url));
  const siteRoot = join(here, '..', 'site');
  const port = Number(process.env.PORT ?? process.argv[2] ?? 8123);
  const staticServer = createStaticServer(siteRoot);
  const { port: actualPort } = await staticServer.listen(port, '127.0.0.1');
  console.log(`proof public site serving ${siteRoot}`);
  console.log(`open http://127.0.0.1:${actualPort}/  (Ctrl+C to stop)`);

  const shutdown = async () => {
    await staticServer.close();
    process.exit(0);
  };
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
}
