#!/usr/bin/env node
/**
 * serve.mjs —— 零依赖本地 HTTP 静态服务器（仅绑定 127.0.0.1，仅服务本工作区）。
 *
 * 特性：
 *  - 支持 Range 请求（206 Partial Content + Content-Range），供浏览器真实发起
 *    `Range: bytes=start-end` 读取；
 *  - 每个请求输出一行 JSONL 日志（stdout），便于核验“整轮四次读取 / 4224 字节”；
 *  - 目录穿越防护、常见 MIME、HEAD 支持、no-store。
 *
 * 用法：node scripts/serve.mjs [--port 8123] [--host 127.0.0.1]
 * 也可用 python3 -m http.server 8123（Python 3.7+ 自带 Range 支持）。
 */

import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
export const DEFAULT_ROOT = path.resolve(scriptDir, '..');

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.htm': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.pcm': 'application/octet-stream',
  '.bin': 'application/octet-stream',
  '.md': 'text/markdown; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.ico': 'image/x-icon',
  '.txt': 'text/plain; charset=utf-8',
};

function parseRangeHeader(rangeHeader, total) {
  const match = /^bytes=(\d*)-(\d*)$/.exec(String(rangeHeader).trim());
  if (!match) return { invalid: true };
  let start;
  let end;
  if (match[1] === '' && match[2] !== '') {
    // 后缀范围 bytes=-N：最后 N 字节
    const suffix = Number(match[2]);
    if (!Number.isInteger(suffix) || suffix <= 0) return { invalid: true };
    start = Math.max(0, total - suffix);
    end = total - 1;
  } else {
    start = match[1] === '' ? 0 : Number(match[1]);
    end = match[2] === '' ? total - 1 : Number(match[2]);
  }
  if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end < start || start >= total) {
    return { unsatisfiable: true };
  }
  end = Math.min(end, total - 1);
  return { start, end };
}

function createHandler({ root, logger }) {
  return function handler(req, res) {
    const requestUrl = new URL(req.url, 'http://127.0.0.1');
    let pathname;
    try {
      pathname = decodeURIComponent(requestUrl.pathname);
    } catch {
      res.writeHead(400, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('Bad Request: malformed URL encoding');
      return;
    }
    if (pathname === '/') pathname = '/index.html';

    // '.' + pathname 避免 path.resolve(root, '/abs') 被绝对路径带偏。
    const filePath = path.resolve(root, `.${pathname}`);
    if (filePath !== root && !filePath.startsWith(root + path.sep)) {
      res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('Forbidden');
      logger?.({ ts: new Date().toISOString(), method: req.method, path: pathname, status: 403 });
      return;
    }

    fs.stat(filePath, (statErr, stat) => {
      if (statErr || !stat.isFile()) {
        res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('Not Found');
        logger?.({ ts: new Date().toISOString(), method: req.method, path: pathname, status: 404 });
        return;
      }

      const total = stat.size;
      const contentType = MIME_TYPES[path.extname(filePath).toLowerCase()] ?? 'application/octet-stream';
      const range = req.headers.range ? parseRangeHeader(req.headers.range, total) : null;

      if (range?.invalid) {
        res.writeHead(416, { 'Content-Range': `bytes */${total}`, 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('Range Not Satisfiable');
        logger?.({ ts: new Date().toISOString(), method: req.method, path: pathname, status: 416, range: req.headers.range ?? null });
        return;
      }
      if (range?.unsatisfiable) {
        res.writeHead(416, { 'Content-Range': `bytes */${total}`, 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('Range Not Satisfiable');
        logger?.({
          ts: new Date().toISOString(), method: req.method, path: pathname, status: 416,
          range: req.headers.range ?? null, totalBytes: total,
        });
        return;
      }

      const start = range ? range.start : 0;
      const end = range ? range.end : total - 1;
      const servedBytes = end - start + 1;
      const status = range ? 206 : 200;
      const headers = {
        'Content-Type': contentType,
        'Accept-Ranges': 'bytes',
        'Content-Length': servedBytes,
        'Cache-Control': 'no-store',
        ...(range ? { 'Content-Range': `bytes ${start}-${end}/${total}` } : {}),
      };

      res.writeHead(status, headers);
      logger?.({
        ts: new Date().toISOString(),
        method: req.method,
        path: requestUrl.pathname,
        status,
        range: req.headers.range ?? null,
        start,
        end,
        servedBytes,
        totalBytes: total,
      });

      if (req.method === 'HEAD') {
        res.end();
        return;
      }
      const stream = fs.createReadStream(filePath, { start, end });
      stream.on('error', () => {
        try {
          res.destroy();
        } catch {
          /* noop */
        }
      });
      stream.pipe(res);
    });
  };
}

export function createStaticServer(options = {}) {
  const root = path.resolve(options.root ?? DEFAULT_ROOT);
  const logger = options.logger ?? ((entry) => process.stdout.write(`${JSON.stringify(entry)}\n`));
  return http.createServer(createHandler({ root, logger }));
}

function parseCliArgs(argv) {
  const opts = { port: 8123, host: '127.0.0.1', root: DEFAULT_ROOT };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--port' || arg === '-p') opts.port = Number(argv[++i]);
    else if (arg.startsWith('--port=')) opts.port = Number(arg.slice('--port='.length));
    else if (arg === '--host') opts.host = argv[++i];
    else if (arg.startsWith('--host=')) opts.host = arg.slice('--host='.length);
    else if (arg === '--root') opts.root = path.resolve(argv[++i]);
    else if (arg.startsWith('--root=')) opts.root = path.resolve(arg.slice('--root='.length));
  }
  if (!Number.isInteger(opts.port) || opts.port < 1 || opts.port > 65535) {
    throw new RangeError(`invalid port: ${opts.port}`);
  }
  return opts;
}

const invokedDirectly =
  process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);

if (invokedDirectly) {
  const { port, host, root } = parseCliArgs(process.argv.slice(2));
  const server = createStaticServer({ root });
  server.listen(port, host, () => {
    process.stdout.write(`[serve] static root=${root}\n`);
    process.stdout.write(`[serve] entry: http://${host}:${port}/\n`);
    process.stdout.write(`[serve] browser tests: http://${host}:${port}/tests/browser.html\n`);
    process.stdout.write('[serve] JSONL request log follows:\n');
  });
  const shutdown = () => server.close(() => process.exit(0));
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
}
