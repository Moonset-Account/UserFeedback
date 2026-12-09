#!/usr/bin/env node
// 零依赖本地静态文件服务器，用于打开浏览器核验入口。
// 用法：node scripts/serve.mjs [--port 8123] [--root .]
// 也可直接用：python3 -m http.server 8123
// 仅监听 127.0.0.1，不访问任何外部目标。

import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { dirname, join, normalize, resolve, extname } from 'node:path';
import { fileURLToPath } from 'node:url';

const SCRIPT_DIR = dirname(fileURLToPath(import.meta.url));
const DEFAULT_ROOT = resolve(SCRIPT_DIR, '..');

function parseArgs(argv) {
  const args = { port: Number(process.env.PORT ?? 8123), root: DEFAULT_ROOT, host: '127.0.0.1' };
  for (let i = 2; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--port' || arg === '-p') args.port = Number(argv[++i]);
    else if (arg.startsWith('--port=')) args.port = Number(arg.slice('--port='.length));
    else if (arg === '--root') args.root = resolve(argv[++i]);
    else if (arg.startsWith('--root=')) args.root = resolve(arg.slice('--root='.length));
    else if (arg === '--host') args.host = argv[++i];
    else if (arg === '--help' || arg === '-h') {
      console.log('用法: node scripts/serve.mjs [--port 8123] [--root <目录>] [--host 127.0.0.1]');
      process.exit(0);
    }
  }
  if (!Number.isInteger(args.port) || args.port <= 0 || args.port > 65535) {
    throw new Error(`非法端口: ${args.port}`);
  }
  return args;
}

const MIME = new Map([
  ['.html', 'text/html; charset=utf-8'],
  ['.htm', 'text/html; charset=utf-8'],
  ['.js', 'text/javascript; charset=utf-8'],
  ['.mjs', 'text/javascript; charset=utf-8'],
  ['.cjs', 'text/javascript; charset=utf-8'],
  ['.css', 'text/css; charset=utf-8'],
  ['.json', 'application/json; charset=utf-8'],
  ['.map', 'application/json; charset=utf-8'],
  ['.svg', 'image/svg+xml'],
  ['.png', 'image/png'],
  ['.jpg', 'image/jpeg'],
  ['.jpeg', 'image/jpeg'],
  ['.gif', 'image/gif'],
  ['.webp', 'image/webp'],
  ['.ico', 'image/x-icon'],
  ['.txt', 'text/plain; charset=utf-8'],
  ['.md', 'text/markdown; charset=utf-8'],
]);

function sendError(res, status, message) {
  const body = `${status} ${message}\n`;
  res.writeHead(status, {
    'Content-Type': 'text/plain; charset=utf-8',
    'Content-Length': Buffer.byteLength(body),
    'Cache-Control': 'no-store',
  });
  res.end(body);
}

async function resolveSafePath(root, urlPathname) {
  let decoded;
  try {
    decoded = decodeURIComponent(urlPathname.split('?')[0]);
  } catch {
    return null;
  }
  // 去掉开头的 /，normalize 后必须仍在 root 内（防路径穿越）。
  const relative = normalize(decoded.replace(/^\/+/, ''));
  if (relative.startsWith('..') || relative === '..') return null;
  const filePath = resolve(root, relative);
  const rootWithSep = root.endsWith('/') ? root : `${root}/`;
  if (filePath !== root && !filePath.startsWith(rootWithSep)) return null;
  return filePath;
}

export function createStaticServer(root = DEFAULT_ROOT) {
  return createServer(async (req, res) => {
    try {
      if (req.method !== 'GET' && req.method !== 'HEAD') {
        sendError(res, 405, 'Method Not Allowed');
        return;
      }
      const url = new URL(req.url ?? '/', 'http://localhost');
      if (url.pathname === '/__health') {
        const body = JSON.stringify({ ok: true, root });
        res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
        res.end(body);
        return;
      }

      let filePath = await resolveSafePath(root, url.pathname);
      if (!filePath) {
        sendError(res, 400, 'Bad Request');
        return;
      }

      let info;
      try {
        info = await stat(filePath);
      } catch {
        // 目录 → index.html（仅根目录与任意目录下的 index.html）
        if (url.pathname.endsWith('/') || url.pathname === '/') {
          filePath = join(filePath, 'index.html');
        } else if (existsSync(join(filePath, 'index.html'))) {
          filePath = join(filePath, 'index.html');
        } else {
          sendError(res, 404, 'Not Found');
          return;
        }
        try {
          info = await stat(filePath);
        } catch {
          sendError(res, 404, 'Not Found');
          return;
        }
      }

      if (info.isDirectory()) {
        filePath = join(filePath, 'index.html');
        try {
          info = await stat(filePath);
        } catch {
          sendError(res, 404, 'Not Found');
          return;
        }
      }
      if (!info.isFile()) {
        sendError(res, 404, 'Not Found');
        return;
      }

      const ext = extname(filePath).toLowerCase();
      const type = MIME.get(ext) ?? 'application/octet-stream';
      const data = await readFile(filePath);
      res.writeHead(200, {
        'Content-Type': type,
        'Content-Length': data.length,
        // 合成样例迭代频繁，本地核验不缓存，避免拿到旧 map。
        'Cache-Control': 'no-store',
        'X-Content-Type-Options': 'nosniff',
        'Referrer-Policy': 'no-referrer',
      });
      if (req.method === 'HEAD') res.end();
      else res.end(data);
    } catch (error) {
      sendError(res, 500, 'Internal Server Error');
      console.error('[serve]', error);
    }
  });
}

// 直接运行时启动；被测试 import 时不自动监听。
if (import.meta.url === `file://${process.argv[1]}`) {
  const args = parseArgs(process.argv);
  const server = createStaticServer(args.root);
  server.listen(args.port, args.host, () => {
    const url = `http://${args.host === '0.0.0.0' ? '127.0.0.1' : args.host}:${args.port}/`;
    console.log(`[serve] 静态根目录: ${args.root}`);
    console.log(`[serve] 浏览器入口: ${url}`);
    console.log('[serve] 仅监听本机；Ctrl+C 停止。');
  });
  for (const signal of ['SIGINT', 'SIGTERM']) {
    process.on(signal, () => server.close(() => process.exit(0)));
  }
}
