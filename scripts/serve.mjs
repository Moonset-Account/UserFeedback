// scripts/serve.mjs
// ---------------------------------------------------------------------------
// Minimal zero-dependency static file server for local verification only.
// Binds to 127.0.0.1 by default and serves the workspace root. No installs,
// no external network behavior.
//
// Usage:
//   node scripts/serve.mjs [--port 8123] [--host 127.0.0.1]
//   PORT=8123 node scripts/serve.mjs
// ---------------------------------------------------------------------------

import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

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

function parseArgs(argv) {
  const options = { port: Number(process.env.PORT) || 8123, host: process.env.HOST || '127.0.0.1' };
  for (let i = 2; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--port' || arg === '-p') {
      options.port = Number(argv[i + 1]);
      i += 1;
    } else if (arg.startsWith('--port=')) {
      options.port = Number(arg.slice('--port='.length));
    } else if (arg === '--host' || arg === '-h') {
      options.host = argv[i + 1];
      i += 1;
    } else if (arg.startsWith('--host=')) {
      options.host = arg.slice('--host='.length);
    }
  }
  if (!Number.isInteger(options.port) || options.port < 1 || options.port > 65535) {
    throw new Error(`invalid port: ${options.port}`);
  }
  return options;
}

function safeResolve(urlPathname) {
  const decoded = decodeURIComponent(urlPathname);
  const normalized = path.posix.normalize(decoded);
  const relative = normalized.replace(/^\/+/, '');
  const absolute = path.resolve(ROOT, relative);
  const rootWithSep = ROOT.endsWith(path.sep) ? ROOT : ROOT + path.sep;
  if (absolute !== ROOT && !absolute.startsWith(rootWithSep)) {
    return null;
  }
  return absolute;
}

const server = createServer(async (req, res) => {
  try {
    const url = new URL(req.url || '/', 'http://localhost');
    let filePath = safeResolve(url.pathname);
    if (!filePath) {
      res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('403 Forbidden');
      return;
    }

    let info;
    try {
      info = await stat(filePath);
    } catch {
      info = null;
    }

    if (info && info.isDirectory()) {
      filePath = path.join(filePath, 'index.html');
      if (!existsSync(filePath)) {
        res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('404 Not Found (directory has no index.html)');
        return;
      }
    } else if (!info) {
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('404 Not Found');
      return;
    }

    const data = await readFile(filePath);
    const ext = path.extname(filePath).toLowerCase();
    res.writeHead(200, {
      'Content-Type': MIME.get(ext) || 'application/octet-stream',
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
      'Content-Length': data.length,
    });
    res.end(data);
  } catch (error) {
    res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
    res.end(`500 Internal Server Error: ${error.message}`);
  }
});

const options = parseArgs(process.argv);
server.listen(options.port, options.host, () => {
  console.log(`Static server serving: ${ROOT}`);
  console.log(`  Entry page : http://${options.host}:${options.port}/index.html`);
  console.log(`  Browser tests: http://${options.host}:${options.port}/tests/verify.html`);
  console.log('Press Ctrl+C to stop.');
});

const shutdown = () => {
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(0), 1000).unref();
};
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
