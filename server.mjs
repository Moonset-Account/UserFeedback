/**
 * Minimal dependency-free static file server for local verification.
 *
 * Serves ./public and ./src (the page imports ../src/reassembler.js).
 * Binds to 127.0.0.1 only; no outbound requests, no directory listing.
 */
import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { extname, join, normalize, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('.', import.meta.url));
const PORT = Number(process.env.PORT || 5173);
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

const ALLOWED_DIRS = ['public', 'src'];

// Page assets live in public/ but are served at the root; the page imports the
// engine as /src/reassembler.js, served from src/.
function resolveRequestPath(urlPath) {
  const clean = normalize(decodeURIComponent(urlPath.split('?')[0] || '/'));
  if (clean.includes('\0')) return null;

  const parts = clean.split(/[/\\]+/).filter(Boolean);
  if (parts.length === 0) return { file: join(ROOT, 'public', 'index.html') };
  if (parts.some((part) => part === '..' || part.startsWith('.'))) return null;

  if (parts[0] === 'src') {
    if (!ALLOWED_DIRS.includes(parts[0])) return null;
    return { file: join(ROOT, ...parts) };
  }

  return { file: join(ROOT, 'public', ...parts) };
}

const server = createServer(async (req, res) => {
  if (req.method !== 'GET' && req.method !== 'HEAD') {
    res.writeHead(405, { Allow: 'GET, HEAD' }).end();
    return;
  }

  const target = resolveRequestPath(req.url || '/');
  if (!target) {
    res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' }).end('Not found');
    return;
  }

  try {
    const info = await stat(target.file);
    if (!info.isFile() || target.file.split(sep).includes('node_modules')) {
      res.writeHead(404).end();
      return;
    }
    const body = await readFile(target.file);
    res.writeHead(200, {
      'Content-Type': MIME[extname(target.file)] || 'application/octet-stream',
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
    });
    if (req.method === 'HEAD') res.end();
    else res.end(body);
  } catch {
    res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' }).end('Not found');
  }
});

server.listen(PORT, HOST, () => {
  const address = server.address();
  console.log(`Receipt resequencer ready: http://${HOST}:${address.port}/`);
  console.log('All data is synthetic and client-side. Press Ctrl+C to stop.');
});
