#!/usr/bin/env node
/**
 * Zero-dependency local static server for the offline proof pack.
 *
 * Serves ONLY the allow-listed public files:
 *   /                     -> public/index.html        (demo shell)
 *   /app.js               -> public/app.js
 *   /core.mjs             -> public/core.mjs
 *   /styles.css           -> public/styles.css
 *   /data/en.json         -> exactly 512 bytes
 *   /data/fr.json         -> exactly 512 bytes
 *   /assets/cover.bin     -> exactly 4096 bytes
 *
 * Everything else (including the same-named staff cover under fixtures/) is a
 * hard 404. The server never reads from fixtures/. Optional ?delay=<ms> on an
 * allow-listed path delays the response to reproduce late-arriving responses;
 * the body bytes are identical with or without it.
 */
import http from 'node:http';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { FORBIDDEN_MARKERS, FORBIDDEN_NAMESPACES } from './lib/contract.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)));
const PUBLIC_DIR = path.join(ROOT, 'public');

const ALLOW = new Map([
  ['/', { file: 'index.html', type: 'text/html; charset=utf-8' }],
  ['/index.html', { file: 'index.html', type: 'text/html; charset=utf-8' }],
  ['/app.js', { file: 'app.js', type: 'text/javascript; charset=utf-8' }],
  ['/core.mjs', { file: 'core.mjs', type: 'text/javascript; charset=utf-8' }],
  ['/styles.css', { file: 'styles.css', type: 'text/css; charset=utf-8' }],
  ['/data/en.json', { file: 'data/en.json', type: 'application/json; charset=utf-8' }],
  ['/data/fr.json', { file: 'data/fr.json', type: 'application/json; charset=utf-8' }],
  ['/assets/cover.bin', { file: 'assets/cover.bin', type: 'image/png' }],
]);

export const FIXED_BYTES = Object.freeze({
  '/data/en.json': 512,
  '/data/fr.json': 512,
  '/assets/cover.bin': 4096,
});

export const PUBLIC_BUDGET_BYTES = 512 + 512 + 4096;

/**
 * Last-line-of-defence audit: no public response body may carry an internal
 * marker or spell out the internal namespace. Runs on every response.
 */
export function auditPublicBody(label, body) {
  const text = Buffer.isBuffer(body) ? body.toString('latin1') : String(body);
  const hits = [
    ...FORBIDDEN_MARKERS.filter((token) => text.includes(token)),
    ...FORBIDDEN_NAMESPACES.filter((token) => text.includes(token)),
  ];
  if (hits.length !== 0) {
    throw new Error(`refusing to serve ${label}: internal token(s) ${hits.join(', ')}`);
  }
}

const SECURITY_HEADERS = Object.freeze({
  'x-content-type-options': 'nosniff',
  'referrer-policy': 'no-referrer',
  'cross-origin-resource-policy': 'same-origin',
  'x-frame-options': 'DENY',
  'cache-control': 'no-store',
  // The demo only needs same-origin scripts + data-URI images.
  'content-security-policy':
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; " +
    "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
});

function parseDelay(searchParams) {
  const raw = searchParams.get('delay');
  if (raw === null) return 0;
  const value = Number(raw);
  if (!Number.isFinite(value) || value <= 0) return 0;
  return Math.min(Math.floor(value), 3000);
}

function send(res, status, headers, body) {
  res.writeHead(status, { ...SECURITY_HEADERS, ...headers });
  if (body) res.end(body);
  else res.end();
}

function notFound(res, method) {
  const body = Buffer.from('Not Found\n', 'utf8');
  send(res, 404, {
    'content-type': 'text/plain; charset=utf-8',
    'content-length': String(body.length),
    'x-body-bytes': String(body.length),
  }, method === 'HEAD' ? null : body);
}

export function createServer() {
  const cache = new Map();

  async function getPublic(urlPath) {
    const entry = ALLOW.get(urlPath);
    if (!entry) return null;
    if (!cache.has(entry.file)) {
      cache.set(entry.file, await readFile(path.join(PUBLIC_DIR, entry.file)));
    }
    return { entry, body: cache.get(entry.file) };
  }

  return http.createServer(async (req, res) => {
    const method = req.method ?? 'GET';
    if (method !== 'GET' && method !== 'HEAD') {
      send(res, 405, { allow: 'GET, HEAD' }, Buffer.from('Method Not Allowed\n'));
      return;
    }

    let url;
    try {
      url = new URL(req.url ?? '/', 'http://localhost');
    } catch {
      notFound(res, method);
      return;
    }

    // Only the exact allow-list keys are reachable: no decoding tricks, no
    // path traversal, no fixtures/ and no staff paths.
    const resolved = await getPublic(url.pathname).catch(() => null);
    if (!resolved) {
      notFound(res, method);
      return;
    }

    const { entry, body } = resolved;
    const fixed = FIXED_BYTES[url.pathname];
    if (fixed !== undefined && body.length !== fixed) {
      // Fail closed if the build step was skipped or tampered with.
      send(res, 500, { 'content-type': 'text/plain; charset=utf-8' },
        Buffer.from('asset size contract violated\n'));
      return;
    }

    try {
      auditPublicBody(url.pathname, body);
    } catch {
      send(res, 500, { 'content-type': 'text/plain; charset=utf-8' },
        Buffer.from('publication contract violated\n'));
      return;
    }

    const delay = parseDelay(url.searchParams);
    if (delay > 0) await new Promise((resolve) => setTimeout(resolve, delay));

    send(res, 200, {
      'content-type': entry.type,
      'content-length': String(body.length),
      'x-body-bytes': String(body.length),
      'x-proof-locale': url.pathname.startsWith('/data/')
        ? url.pathname.slice('/data/'.length, -'.json'.length)
        : 'shared',
    }, method === 'HEAD' ? null : body);
  });
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);

if (isMain) {
  const port = Number(process.env.PORT ?? 4173);
  const host = process.env.HOST ?? '127.0.0.1';
  const server = createServer();
  server.listen(port, host, () => {
    const address = server.address();
    console.log(`offline proof pack: http://${address.address}:${address.port}/`);
    console.log('serving public only; /staff/*, /fixtures/* -> 404');
  });
  const shutdown = () => server.close(() => process.exit(0));
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
}
