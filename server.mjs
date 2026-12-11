// Minimal dependency-free static server for local development only.
// It binds to 127.0.0.1, serves files under this project root, refuses
// path traversal and dotfiles, and never makes outbound requests.
import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { extname, join, normalize, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(fileURLToPath(new URL('.', import.meta.url)));
const HOST = '127.0.0.1';

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
};

export function createStaticServer({ root = ROOT } = {}) {
  const rootDir = resolve(root);

  return createServer(async (req, res) => {
    const send = (status, body, type = 'text/plain; charset=utf-8', extra = {}) => {
      res.writeHead(status, {
        'Content-Type': type,
        'X-Content-Type-Options': 'nosniff',
        'Cache-Control': 'no-store',
        ...extra,
      });
      res.end(body);
    };

    if (req.method !== 'GET' && req.method !== 'HEAD') {
      return send(405, 'method not allowed', 'text/plain; charset=utf-8', { Allow: 'GET, HEAD' });
    }

    let pathname;
    try {
      pathname = decodeURIComponent(new URL(req.url, `http://${HOST}`).pathname);
    } catch {
      return send(400, 'bad request');
    }
    if (pathname === '/') pathname = '/index.html';
    if (pathname.includes('\0')) return send(400, 'bad request');

    // Resolve inside the root and verify containment after normalisation.
    const target = resolve(join(rootDir, normalize(pathname)));
    if (target !== rootDir && !target.startsWith(rootDir + sep)) {
      return send(403, 'forbidden');
    }
    // Do not serve dotfiles or dot-directories (e.g. .git).
    const relative = target.slice(rootDir.length + 1);
    if (relative.split(sep).some((part) => part.startsWith('.'))) {
      return send(404, 'not found');
    }

    try {
      const info = await stat(target);
      if (!info.isFile()) return send(404, 'not found');
      const body = req.method === 'HEAD' ? '' : await readFile(target);
      return send(200, body, MIME[extname(target)] ?? 'application/octet-stream');
    } catch {
      return send(404, 'not found');
    }
  });
}

const isMain = process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) {
  const port = Number.parseInt(process.env.PORT ?? '8080', 10);
  const server = createStaticServer();
  server.listen(port, HOST, () => {
    const { port: actual } = server.address();
    console.log(`serving http://${HOST}:${actual}/`);
  });
  const shutdown = () => server.close(() => process.exit(0));
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
}
