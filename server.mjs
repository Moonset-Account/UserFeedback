#!/usr/bin/env node
/*
 * 零依赖本地静态服务器。
 * 只监听 127.0.0.1，只服务 ./public 目录，拒绝目录穿越与隐藏文件。
 * 不联网、不代理、不执行任何构建。
 *
 * 用法：node server.mjs [--port 5173]
 */
import http from 'node:http';
import { createReadStream } from 'node:fs';
import { stat } from 'node:fs/promises';
import { extname, normalize, join, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(fileURLToPath(new URL('./public', import.meta.url)));
const HOST = '127.0.0.1';

const MIME = new Map([
  ['.html', 'text/html; charset=utf-8'],
  ['.js', 'text/javascript; charset=utf-8'],
  ['.mjs', 'text/javascript; charset=utf-8'],
  ['.css', 'text/css; charset=utf-8'],
  ['.json', 'application/json; charset=utf-8'],
  ['.svg', 'image/svg+xml'],
  ['.ico', 'image/x-icon'],
  ['.png', 'image/png'],
  ['.map', 'application/json; charset=utf-8'],
]);

const SECURITY_HEADERS = {
  'Content-Security-Policy':
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'no-referrer',
  'Cross-Origin-Resource-Policy': 'same-origin',
  'Cache-Control': 'no-store',
};

function parseArgs(argv) {
  const args = { port: 5173 };
  for (let i = 0; i < argv.length; i += 1) {
    if (argv[i] === '--port') {
      const value = Number(argv[i + 1]);
      if (!Number.isInteger(value) || value < 0 || value > 65535) {
        throw new Error('--port 必须是 0-65535 的整数（0 表示自动分配）');
      }
      args.port = value;
      i += 1;
    }
  }
  return args;
}

function resolveRequestPath(rawUrl) {
  let pathname;
  try {
    pathname = decodeURIComponent(new URL(rawUrl, `http://${HOST}`).pathname);
  } catch {
    return { status: 400 };
  }
  if (pathname.includes('\0')) return { status: 400 };
  if (pathname.endsWith('/')) pathname += 'index.html';
  const normalized = normalize(pathname).replace(/^([/\\])+/, '');
  if (normalized.split(/[/\\]/).some((segment) => segment.startsWith('.'))) {
    return { status: 404 };
  }
  const absolute = join(ROOT, normalized);
  if (absolute !== ROOT && !absolute.startsWith(ROOT + sep)) return { status: 403 };
  return { status: 200, absolute };
}

const server = http.createServer(async (req, res) => {
  const method = req.method ?? 'GET';
  if (method !== 'GET' && method !== 'HEAD') {
    res.writeHead(405, { ...SECURITY_HEADERS, Allow: 'GET, HEAD', 'Content-Type': 'text/plain; charset=utf-8' });
    res.end('仅支持 GET/HEAD\n');
    return;
  }

  const resolved = resolveRequestPath(req.url ?? '/');
  if (resolved.status !== 200) {
    res.writeHead(resolved.status, {
      ...SECURITY_HEADERS,
      'Content-Type': 'text/plain; charset=utf-8',
    });
    res.end(resolved.status === 403 ? '禁止访问\n' : resolved.status === 400 ? '请求无效\n' : '未找到\n');
    return;
  }

  try {
    const info = await stat(resolved.absolute);
    if (!info.isFile()) {
      res.writeHead(404, { ...SECURITY_HEADERS, 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('未找到\n');
      return;
    }
    const type = MIME.get(extname(resolved.absolute).toLowerCase()) ?? 'application/octet-stream';
    res.writeHead(200, {
      ...SECURITY_HEADERS,
      'Content-Type': type,
      'Content-Length': info.size,
    });
    if (method === 'HEAD') {
      res.end();
      return;
    }
    createReadStream(resolved.absolute).pipe(res);
  } catch (error) {
    if (error && error.code === 'ENOENT') {
      res.writeHead(404, { ...SECURITY_HEADERS, 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('未找到\n');
      return;
    }
    res.writeHead(500, { ...SECURITY_HEADERS, 'Content-Type': 'text/plain; charset=utf-8' });
    res.end('服务器错误\n');
  }
});

server.on('clientError', (_error, socket) => {
  if (socket.writable) socket.end('HTTP/1.1 400 Bad Request\r\n\r\n');
});

let options;
try {
  options = parseArgs(process.argv.slice(2));
} catch (error) {
  console.error(error.message);
  process.exit(1);
}

server.listen(options.port, HOST, () => {
  const { port } = server.address();
  console.log(`本地服务已启动：http://${HOST}:${port}/`);
  console.log(`静态根目录：${ROOT}`);
  console.log('仅监听本机回环地址，按 Ctrl+C 停止。');
  // 供自动化测试读取实际端口（--port 0 时由系统分配）。
  console.log(`ANNOTATION_LISTENING ${port}`);
});

for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => {
    server.close(() => process.exit(0));
  });
}
