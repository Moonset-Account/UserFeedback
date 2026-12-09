// Minimal local static file server for the browser entry.
// Usage: node scripts/serve.mjs [port]   (default 8123, binds 127.0.0.1 only)
//
// Serves only files inside the workspace root; resolves paths and rejects any
// escape attempt. No network dependencies, no external access.
import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { resolve, normalize, join, extname, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const workspaceRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..');

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.htm': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml; charset=utf-8',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.webp': 'image/webp',
  '.ico': 'image/x-icon',
  '.txt': 'text/plain; charset=utf-8',
  '.md': 'text/markdown; charset=utf-8',
  '.map': 'application/json; charset=utf-8',
};

export function safeResolvePath(rootDir, urlPathname) {
  const decoded = decodeURIComponent(urlPathname.split('?')[0]);
  const normalized = normalize(join(rootDir, decoded));
  if (normalized !== rootDir && !normalized.startsWith(rootDir + '/')) return null;
  return normalized;
}

/** Create the static server without listening (used by tests and the CLI). */
export function createStaticServer(rootDir = workspaceRoot) {
  return createServer(async (req, res) => {
    try {
      if (req.method !== 'GET' && req.method !== 'HEAD') {
        res.writeHead(405, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('Method Not Allowed');
        return;
      }
      const pathname = req.url ?? '/';
      let filePath = safeResolvePath(rootDir, pathname);
      if (!filePath) {
        res.writeHead(400, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('Bad request');
        return;
      }

      let info;
      try {
        info = await stat(filePath);
      } catch {
        // Directory -> index.html
        filePath = join(filePath, 'index.html');
        try {
          info = await stat(filePath);
        } catch {
          res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
          res.end('Not Found');
          return;
        }
      }
      if (info.isDirectory()) {
        filePath = join(filePath, 'index.html');
        info = await stat(filePath);
      }
      if (!info.isFile()) {
        res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('Not Found');
        return;
      }

      const type = MIME[extname(filePath).toLowerCase()] ?? 'application/octet-stream';
      res.writeHead(200, {
        'Content-Type': type,
        'Cache-Control': 'no-cache',
        'X-Content-Type-Options': 'nosniff',
        'Referrer-Policy': 'no-referrer',
      });
      if (req.method === 'HEAD') {
        res.end();
        return;
      }
      const data = await readFile(filePath);
      res.end(data);
    } catch (err) {
      res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end(`Server error: ${err?.message ?? err}`);
    }
  });
}

// Direct execution: node scripts/serve.mjs [port]
const invokedDirectly = process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (invokedDirectly) {
  const port = Number(process.argv[2] ?? process.env.PORT ?? 8123);
  const host = '127.0.0.1';
  const server = createStaticServer(workspaceRoot);
  server.listen(port, host, () => {
    console.log(`Legend merge workspace serving at http://${host}:${port}/`);
    console.log(`Browser entry: http://${host}:${port}/index.html`);
    console.log(`Browser tests:  http://${host}:${port}/tests/browser-tests.html`);
    console.log(`Root: ${workspaceRoot}`);
  });
}
