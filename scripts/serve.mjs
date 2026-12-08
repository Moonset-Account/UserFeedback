// 零依赖本地静态服务器（仅绑定 127.0.0.1），用于浏览器入口与核验。
// 用法：node scripts/serve.mjs [--port 8123] [--root .]
// 也可在代码中 import { startServer } from './serve.mjs' 供 verify.mjs 使用。

import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs';
import { dirname, join, normalize, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const DEFAULT_ROOT = resolve(HERE, '..');

const MIME = new Map([
  ['.html', 'text/html; charset=utf-8'],
  ['.htm', 'text/html; charset=utf-8'],
  ['.js', 'text/javascript; charset=utf-8'],
  ['.mjs', 'text/javascript; charset=utf-8'],
  ['.css', 'text/css; charset=utf-8'],
  ['.json', 'application/json; charset=utf-8'],
  ['.map', 'application/json; charset=utf-8'],
  ['.svg', 'image/svg+xml'],
  ['.png', 'image/png'],
  ['.jpg', 'image/jpeg'],
  ['.jpeg', 'image/jpeg'],
  ['.gif', 'image/gif'],
  ['.ico', 'image/x-icon'],
  ['.txt', 'text/plain; charset=utf-8'],
  ['.md', 'text/markdown; charset=utf-8'],
]);

function parseArgs(argv) {
  const opts = { port: Number(process.env.PORT) || 8123, root: DEFAULT_ROOT, host: '127.0.0.1', quiet: false };
  for (let i = 2; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--port') opts.port = Number(argv[++i]);
    else if (arg.startsWith('--port=')) opts.port = Number(arg.split('=')[1]);
    else if (arg === '--root') opts.root = resolve(argv[++i]);
    else if (arg === '--quiet') opts.quiet = true;
  }
  return opts;
}

export function startServer(options = {}) {
  const root = resolve(options.root ?? DEFAULT_ROOT);
  const host = options.host ?? '127.0.0.1';
  const port = Number(options.port ?? 8123);
  const quiet = Boolean(options.quiet);

  const server = createServer((req, res) => {
    const url = new URL(req.url ?? '/', `http://${host}`);
    let pathname = decodeURIComponent(url.pathname);
    if (pathname === '/') pathname = '/index.html';

    // 防路径穿越：规范化后必须仍在 root 内
    const filePath = normalize(join(root, pathname));
    if (!filePath.startsWith(root + '/') && filePath !== root) {
      res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('403 Forbidden');
      return;
    }

    stat(filePath, (err, st) => {
      if (err || !st.isFile()) {
        res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('404 Not Found');
        if (!quiet) console.log(`[serve] 404 ${req.method} ${url.pathname}`);
        return;
      }
      const ext = filePath.slice(filePath.lastIndexOf('.'));
      res.writeHead(200, {
        'Content-Type': MIME.get(ext) ?? 'application/octet-stream',
        'Cache-Control': 'no-store',
        'X-Content-Type-Options': 'nosniff',
      });
      readFile(filePath, (readErr, data) => {
        if (readErr) {
          res.writeHead(500);
          res.end('500 Internal Server Error');
          return;
        }
        res.end(data);
      });
      if (!quiet) console.log(`[serve] 200 ${req.method} ${url.pathname} ${st.size}B`);
    });
  });

  return new Promise((resolvePromise, reject) => {
    server.once('error', reject);
    server.listen(port, host, () => {
      const address = server.address();
      const actualPort = typeof address === 'object' && address ? address.port : port;
      const url = `http://${host}:${actualPort}/`;
      if (!quiet) {
        console.log(`[serve] 静态服务已启动：${url}（根目录 ${root}，仅绑定 ${host}）`);
        console.log('[serve] 浏览器入口：index.html；浏览器测试：tests/browser-tests.html');
      }
      resolvePromise({ server, port: actualPort, host, root, url });
    });
  });
}

const invoked = process.argv[1] ? fileURLToPath(import.meta.url) : '';
if (process.argv[1] && invoked === resolve(process.argv[1])) {
  const opts = parseArgs(process.argv);
  startServer(opts).catch((err) => {
    console.error('[serve] 启动失败：', err);
    process.exit(1);
  });
}
