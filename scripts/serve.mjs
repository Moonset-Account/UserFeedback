#!/usr/bin/env node
// 零依赖本地 HTTP 静态服务器（仅用于本机 localhost 核验）。
// 用法：
//   node scripts/serve.mjs                 # 默认 127.0.0.1:8123，根目录为仓库根
//   node scripts/serve.mjs --port=8080
//   PORT=8080 node scripts/serve.mjs
// 也可被 scripts/verify.mjs 以库形式调用（端口传 0 即由系统分配空闲端口）。
import http from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { extname, join, normalize, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const SCRIPT_DIR = resolve(fileURLToPath(import.meta.url), '..');
export const DEFAULT_ROOT = resolve(SCRIPT_DIR, '..');
export const DEFAULT_HOST = '127.0.0.1';
export const DEFAULT_PORT = Number(process.env.PORT || 8123);

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.htm': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.md': 'text/markdown; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
  '.map': 'application/json; charset=utf-8',
};

function safeJoin(root, pathname) {
  const decoded = decodeURIComponent(pathname);
  const filePath = normalize(join(root, decoded));
  if (filePath !== root && !filePath.startsWith(root + '/')) return null;
  return filePath;
}

export function startStaticServer(options = {}) {
  const root = resolve(options.root || DEFAULT_ROOT);
  const host = options.host || DEFAULT_HOST;
  const port = Number(options.port || 0);
  const quiet = Boolean(options.quiet);
  const requests = [];

  const server = http.createServer(async (req, res) => {
    const started = Date.now();
    const record = { method: req.method, url: req.url, status: 0, bytes: 0, ms: 0 };
    requests.push(record);
    try {
      const url = new URL(req.url, `http://${host}`);
      let pathname = url.pathname;
      if (pathname === '/') pathname = '/index.html';
      let filePath = safeJoin(root, pathname);
      if (!filePath) {
        res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('403 Forbidden');
        record.status = 403;
        return;
      }
      let st = await stat(filePath);
      if (st.isDirectory()) {
        filePath = join(filePath, 'index.html');
        st = await stat(filePath);
      }
      const data = await readFile(filePath);
      const type = MIME[extname(filePath).toLowerCase()] || 'application/octet-stream';
      // no-store：让每次“全新页面”核验都真实回源，避免磁盘缓存干扰请求计数。
      res.writeHead(200, {
        'Content-Type': type,
        'Content-Length': data.length,
        'Cache-Control': 'no-store',
        'X-Content-Type-Options': 'nosniff',
      });
      res.end(data);
      record.status = 200;
      record.bytes = data.length;
      record.ms = Date.now() - started;
      if (!quiet) {
        console.log(`[serve] ${req.method} ${pathname} -> 200 ${data.length}B ${record.ms}ms ${type.split(';')[0]}`);
      }
    } catch (err) {
      const code = err && err.code === 'ENOENT' ? 404 : 500;
      record.status = code;
      if (!res.headersSent) {
        res.writeHead(code, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end(code === 404 ? '404 Not Found' : '500 Internal Server Error');
      }
      if (!quiet) console.log(`[serve] ${req.method} ${req.url} -> ${code} (${err && err.code})`);
    }
  });

  return new Promise((resolvePromise, reject) => {
    server.once('error', reject);
    server.listen(port, host, () => {
      const address = server.address();
      resolvePromise({
        server,
        host,
        port: address.port,
        root,
        requests,
        baseUrl: `http://${host}:${address.port}`,
        close: () => new Promise((r) => server.close(() => r())),
      });
    });
  });
}

function isMainModule() {
  const invoked = process.argv[1] ? resolve(process.argv[1]) : '';
  return invoked === fileURLToPath(import.meta.url);
}

if (isMainModule()) {
  const portArg = process.argv.slice(2).find((a) => a.startsWith('--port='));
  const positional = process.argv.slice(2).find((a) => !a.startsWith('--'));
  const preferredPort = portArg ? Number(portArg.split('=')[1]) : Number(positional || process.env.PORT || DEFAULT_PORT);
  if (!existsSync(DEFAULT_ROOT)) {
    console.error('server root missing:', DEFAULT_ROOT);
    process.exit(1);
  }
  const tryListen = async (port, attempt) => {
    try {
      const s = await startStaticServer({ port });
      console.log('');
      console.log('  校准组件共享运行时演示 · 本地静态服务已启动');
      console.log(`  入口（默认甲先）: ${s.baseUrl}/index.html`);
      console.log(`  反向进入场景    : ${s.baseUrl}/index.html?order=b,a`);
      console.log(`  显式启用丙      : ${s.baseUrl}/index.html?include=c`);
      console.log(`  缺陷对照页      : ${s.baseUrl}/examples/legacy/index.html`);
      console.log('  按 Ctrl+C 停止。');
      console.log('');
      const shutdown = () => { s.close().then(() => process.exit(0)); };
      process.on('SIGINT', shutdown);
      process.on('SIGTERM', shutdown);
    } catch (err) {
      if (err && err.code === 'EADDRINUSE' && attempt < 10) {
        console.log(`[serve] 端口 ${port} 被占用，尝试 ${port + 1}…`);
        await sleep(150);
        return tryListen(port + 1, attempt + 1);
      }
      console.error('静态服务启动失败:', err);
      process.exit(1);
    }
  };
  tryListen(preferredPort, 0);
}

function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }
