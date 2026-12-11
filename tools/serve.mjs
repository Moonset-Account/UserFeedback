#!/usr/bin/env node
// 本地静态服务：仅监听 127.0.0.1，目录白名单 + 安全响应头。
import http from 'node:http';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { MIME, isAllowedPath } from './allowlist.mjs';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'public');

const SECURITY_HEADERS = {
  'Content-Security-Policy':
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; object-src 'none'",
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'no-referrer',
  'Cross-Origin-Opener-Policy': 'same-origin',
  'Cross-Origin-Resource-Policy': 'same-origin',
  'Cache-Control': 'no-store',
  'X-Frame-Options': 'DENY',
};

export function createServer({ rootDir = root } = {}) {
  return http.createServer(async (req, res) => {
    const base = { ...SECURITY_HEADERS };
    if (req.method !== 'GET' && req.method !== 'HEAD') {
      res.writeHead(405, { ...base, Allow: 'GET, HEAD', 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('方法不允许\n');
      return;
    }
    const url = new URL(req.url ?? '/', 'http://127.0.0.1');
    const rel = isAllowedPath(url.pathname);
    if (!rel) {
      res.writeHead(404, { ...base, 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('未找到\n');
      return;
    }
    const abs = path.join(rootDir, rel);
    if (!abs.startsWith(rootDir + path.sep)) {
      res.writeHead(403, { ...base, 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('禁止访问\n');
      return;
    }
    let body;
    try {
      body = await readFile(abs);
    } catch {
      res.writeHead(404, { ...base, 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('未找到\n');
      return;
    }
    const type = MIME[path.extname(abs)] ?? 'application/octet-stream';
    res.writeHead(200, {
      ...base,
      'Content-Type': type,
      'Content-Length': String(body.byteLength),
    });
    res.end(req.method === 'HEAD' ? undefined : body);
  });
}

if (process.argv[1] && import.meta.url === new URL(`file://${process.argv[1]}`).href) {
  const portIndex = process.argv.indexOf('--port');
  const port = portIndex > -1 ? Number(process.argv[portIndex + 1]) : 8787;
  const server = createServer();
  server.listen(port, '127.0.0.1', () => {
    console.log(`本地入口：http://127.0.0.1:${server.address().port}/`);
  });
  const shutdown = () => server.close(() => process.exit(0));
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
}
