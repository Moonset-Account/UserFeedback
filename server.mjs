// 本地静态服务：仅监听回环地址，只提供 web/ 目录下的合成样例文件。
// 无第三方依赖，不代理、不抓取、不记录查询串。
import http from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const DEFAULT_ROOT = path.join(HERE, 'web');
const LOOPBACK = '127.0.0.1';

const MIME = new Map([
  ['.html', 'text/html; charset=utf-8'],
  ['.css', 'text/css; charset=utf-8'],
  ['.js', 'text/javascript; charset=utf-8'],
  ['.mjs', 'text/javascript; charset=utf-8'],
  ['.json', 'application/json; charset=utf-8'],
  ['.svg', 'image/svg+xml'],
  ['.png', 'image/png'],
  ['.ico', 'image/x-icon'],
  ['.txt', 'text/plain; charset=utf-8'],
]);

const CONTENT_SECURITY_POLICY = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self'",
  "img-src 'self' data:",
  "frame-src 'self'",
  "connect-src 'none'",
  "object-src 'none'",
  "base-uri 'none'",
  "form-action 'none'",
  "frame-ancestors 'self'",
].join('; ');

function baseHeaders(extra = {}) {
  return {
    'content-security-policy': CONTENT_SECURITY_POLICY,
    'x-content-type-options': 'nosniff',
    'referrer-policy': 'no-referrer',
    'cross-origin-opener-policy': 'same-origin',
    'cross-origin-resource-policy': 'same-origin',
    'cache-control': 'no-store',
    ...extra,
  };
}

/**
 * 把 URL 路径安全地映射到 root 内的文件路径。
 * 返回 null 表示拒绝（路径穿越、隐藏文件、非法编码、反斜杠、NUL）。
 */
export function resolveStaticPath(root, rawPathname) {
  let decoded;
  try {
    decoded = decodeURIComponent(rawPathname);
  } catch {
    return null;
  }
  if (decoded.includes('\0') || decoded.includes('\\')) return null;
  if (!decoded.startsWith('/')) return null;

  const segments = decoded.split('/').filter((segment) => segment !== '');
  if (segments.some((segment) => segment === '.' || segment === '..' || segment.startsWith('.'))) {
    return null;
  }

  const rootResolved = path.resolve(root);
  let relative = segments.join('/');
  if (relative === '') relative = 'index.html';
  else if (decoded.endsWith('/')) relative += '/index.html';

  const resolved = path.resolve(rootResolved, relative);
  if (resolved !== rootResolved && !resolved.startsWith(rootResolved + path.sep)) return null;
  return resolved;
}

function logLine(log, method, pathname, status) {
  if (typeof log !== 'function') return;
  log(`${method} ${pathname} -> ${status}`);
}

export function createStaticServer({ root = DEFAULT_ROOT, log = () => {} } = {}) {
  const rootResolved = path.resolve(root);

  return http.createServer(async (req, res) => {
    const method = req.method ?? 'GET';
    const url = new URL(req.url ?? '/', `http://${LOOPBACK}`);
    const pathname = url.pathname;

    if (method !== 'GET' && method !== 'HEAD') {
      res.writeHead(405, baseHeaders({ allow: 'GET, HEAD', 'content-type': 'text/plain; charset=utf-8' }));
      res.end('Method Not Allowed');
      logLine(log, method, pathname, 405);
      return;
    }

    const filePath = resolveStaticPath(rootResolved, pathname);
    if (!filePath) {
      res.writeHead(404, baseHeaders({ 'content-type': 'text/plain; charset=utf-8' }));
      res.end(method === 'HEAD' ? undefined : 'Not Found');
      logLine(log, method, pathname, 404);
      return;
    }

    let fileStat;
    try {
      fileStat = await stat(filePath);
    } catch {
      fileStat = null;
    }
    if (!fileStat || !fileStat.isFile()) {
      res.writeHead(404, baseHeaders({ 'content-type': 'text/plain; charset=utf-8' }));
      res.end(method === 'HEAD' ? undefined : 'Not Found');
      logLine(log, method, pathname, 404);
      return;
    }

    let body;
    try {
      body = await readFile(filePath);
    } catch {
      res.writeHead(500, baseHeaders({ 'content-type': 'text/plain; charset=utf-8' }));
      res.end(method === 'HEAD' ? undefined : 'Internal Server Error');
      logLine(log, method, pathname, 500);
      return;
    }

    const contentType = MIME.get(path.extname(filePath).toLowerCase()) ?? 'application/octet-stream';
    res.writeHead(
      200,
      baseHeaders({
        'content-type': contentType,
        'content-length': String(body.byteLength),
      }),
    );
    res.end(method === 'HEAD' ? undefined : body);
    logLine(log, method, pathname, 200);
  });
}

export async function startServer({
  port = 4173,
  root = DEFAULT_ROOT,
  log = () => {},
} = {}) {
  const server = createStaticServer({ root, log });
  await new Promise((resolve, reject) => {
    const onError = (error) => reject(error);
    server.once('error', onError);
    server.listen(port, LOOPBACK, () => {
      server.removeListener('error', onError);
      resolve();
    });
  });
  const { port: actualPort } = server.address();
  return {
    server,
    port: actualPort,
    host: LOOPBACK,
    url: `http://${LOOPBACK}:${actualPort}/`,
    close: () =>
      new Promise((resolve, reject) => {
        server.close((error) => (error ? reject(error) : resolve()));
      }),
  };
}

function parsePort(argv, env) {
  const fromFlag = argv.find((arg) => arg.startsWith('--port='));
  const raw = fromFlag ? fromFlag.slice('--port='.length) : env.PORT;
  if (raw === undefined || raw === '') return 4173;
  const value = Number(raw);
  if (!Number.isInteger(value) || value < 0 || value > 65535) {
    throw new Error(`无效端口：${raw}`);
  }
  return value;
}

const isMain =
  process.argv[1] !== undefined && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);

if (isMain) {
  const port = parsePort(process.argv.slice(2), process.env);
  const instance = await startServer({ port, log: (line) => console.log(line) });
  console.log(`展陈壳样例已启动：${instance.url}`);
  console.log('仅监听 127.0.0.1；按 Ctrl+C 停止。');
  const shutdown = async () => {
    await instance.close().catch(() => {});
    process.exit(0);
  };
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
}
