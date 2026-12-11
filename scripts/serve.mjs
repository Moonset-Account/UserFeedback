#!/usr/bin/env node
/**
 * serve.mjs —— 零依赖本地静态服务器（仅绑定 127.0.0.1，只服务本工作区）。
 *
 * 用法：
 *   node scripts/serve.mjs            # 默认 http://127.0.0.1:8123/
 *   PORT=8200 node scripts/serve.mjs
 *
 * tests/verify.mjs 会 import { createStaticServer } 在随机端口上自启自检，
 * 因此本文件既可以作为浏览器入口的静态服务，也被核验脚本复用。
 */
import { createServer } from 'node:http';
import { createReadStream, statSync } from 'node:fs';
import { join, normalize, resolve, extname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { dirname } from 'node:path';

export const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.sym': 'application/octet-stream',
  '.txt': 'text/plain; charset=utf-8',
  '.md': 'text/markdown; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.ico': 'image/x-icon',
};

function safeResolve(root, urlPath) {
  const decoded = decodeURIComponent(urlPath.split('?')[0]);
  const target = normalize(join(root, decoded));
  if (target !== root && !target.startsWith(root + '/')) return null;
  return target;
}

export function createStaticServer(root = ROOT, onRequest = null) {
  return createServer((req, res) => {
    const started = Date.now();
    const log = (status, bytes = 0) => {
      onRequest?.({
        method: req.method,
        path: req.url?.split('?')[0] ?? '',
        status,
        bytes,
        durationMs: Date.now() - started,
      });
    };

    if (req.method !== 'GET' && req.method !== 'HEAD') {
      res.writeHead(405, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('405 Method Not Allowed');
      log(405);
      return;
    }

    let filePath = safeResolve(root, req.url ?? '/');
    if (!filePath) {
      res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('403 Forbidden');
      log(403);
      return;
    }

    // 目录请求回退到 index.html
    let st;
    try {
      st = statSync(filePath);
    } catch {
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('404 Not Found');
      log(404);
      return;
    }
    if (st.isDirectory()) {
      filePath = join(filePath, 'index.html');
      try {
        st = statSync(filePath);
      } catch {
        res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('404 Not Found');
        log(404);
        return;
      }
    }

    const type = MIME[extname(filePath).toLowerCase()] ?? 'application/octet-stream';
    res.writeHead(200, {
      'Content-Type': type,
      'Content-Length': st.size,
      // 本地核验与开发都取最新文件，避免缓存掩盖改动
      'Cache-Control': 'no-store',
    });
    if (req.method === 'HEAD') {
      res.end();
      log(200, st.size);
      return;
    }
    const stream = createReadStream(filePath);
    stream.on('error', () => {
      if (!res.headersSent) res.writeHead(500);
      res.end('500 Internal Server Error');
      log(500);
    });
    res.on('finish', () => log(200, st.size));
    stream.pipe(res);
  });
}

// 直接运行时启动固定端口服务
if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const port = Number(process.env.PORT ?? 8123);
  const host = process.env.HOST ?? '127.0.0.1';
  const server = createStaticServer(ROOT, (e) => {
    if (e.path.includes('/private/') || e.path.endsWith('.json') || e.status >= 400) {
      console.log(`${e.method} ${e.path} -> ${e.status} ${e.bytes}B ${e.durationMs}ms`);
    }
  });
  server.listen(port, host, () => {
    console.log('');
    console.log('  本地静态服务已启动（仅 localhost）');
    console.log(`  入口：        http://${host}:${port}/`);
    console.log(`  读者·旧版：   http://${host}:${port}/reader.html?release=old`);
    console.log(`  读者·新版：   http://${host}:${port}/reader.html?release=new`);
    console.log(`  内部诊断台：  http://${host}:${port}/console.html`);
    console.log(`  浏览器自测：  http://${host}:${port}/tests/browser-tests.html`);
    console.log('  按 Ctrl+C 停止');
    console.log('');
  });
  const shutdown = () => server.close(() => process.exit(0));
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
}
