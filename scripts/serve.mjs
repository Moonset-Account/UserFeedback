#!/usr/bin/env node
/**
 * 零依赖本地静态文件服务器（仅绑定 127.0.0.1，仅服务本工作区）。
 * 用法：
 *   node scripts/serve.mjs            # 默认 http://127.0.0.1:8123
 *   PORT=8080 node scripts/serve.mjs
 *   node scripts/serve.mjs --port 8080 --root .
 * 也可被 tests/run-headless.mjs 以编程方式启动。
 */
import http from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
export const WORKSPACE_ROOT = path.resolve(__dirname, '..');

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
  ['.md', 'text/markdown; charset=utf-8'],
  ['.txt', 'text/plain; charset=utf-8'],
]);

export function parseArgs(argv) {
  const args = { port: Number(process.env.PORT || 8123), root: WORKSPACE_ROOT, open: false };
  for (let i = 2; i < argv.length; i += 1) {
    const a = argv[i];
    if (a === '--port') args.port = Number(argv[++i]);
    else if (a.startsWith('--port=')) args.port = Number(a.slice('--port='.length));
    else if (a === '--root') args.root = path.resolve(argv[++i]);
    else if (a === '--open') args.open = true;
  }
  if (!Number.isInteger(args.port) || args.port < 1 || args.port > 65535) {
    throw new Error(`非法端口: ${args.port}`);
  }
  return args;
}

export function startServer({ port = 8123, root = WORKSPACE_ROOT } = {}) {
  const rootResolved = path.resolve(root);
  const server = http.createServer(async (req, res) => {
    try {
      const url = new URL(req.url, `http://127.0.0.1:${port}`);
      // 去掉查询串，解码路径；防目录穿越：最终路径必须仍在 root 内。
      const rel = decodeURIComponent(url.pathname).replace(/^\/+/, '');
      let filePath = path.resolve(rootResolved, rel);
      if (filePath !== rootResolved && !filePath.startsWith(rootResolved + path.sep)) {
        res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('403 Forbidden');
        return;
      }
      let info;
      try {
        info = await stat(filePath);
      } catch {
        res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('404 Not Found');
        return;
      }
      if (info.isDirectory()) {
        filePath = path.join(filePath, 'index.html');
        if (!existsSync(filePath)) {
          res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
          res.end('404: 目录下没有 index.html');
          return;
        }
      }
      const data = await readFile(filePath);
      const type = MIME.get(path.extname(filePath).toLowerCase()) || 'application/octet-stream';
      res.writeHead(200, {
        'Content-Type': type,
        'Cache-Control': 'no-store',
        // 仅本地核验用途：允许无头脚本跨 origin 读取（同源场景实际不需要）。
        'Access-Control-Allow-Origin': 'http://127.0.0.1',
      });
      res.end(data);
    } catch (err) {
      res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end(`500 ${err.message}`);
    }
  });
  return new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(port, '127.0.0.1', () => resolve(server));
  });
}

async function main() {
  const args = parseArgs(process.argv);
  const server = await startServer(args);
  const url = `http://127.0.0.1:${args.port}/index.html`;
  console.log(`[serve] 静态服务已启动（仅本机）: ${url}`);
  console.log(`[serve] 浏览器自测页: http://127.0.0.1:${args.port}/index.html?selftest=1`);
  console.log(`[serve] 测试入口:   http://127.0.0.1:${args.port}/tests/browser-tests.html`);
  console.log('[serve] 按 Ctrl+C 停止');
  const shutdown = () => server.close(() => process.exit(0));
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
}

// 仅在被直接执行时启动；被 tests/run-headless.mjs import 时只导出 startServer。
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch((err) => {
    console.error('[serve] 启动失败:', err.message);
    process.exit(1);
  });
}
