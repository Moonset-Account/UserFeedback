// 零依赖本地静态服务器：
//  - 默认原样提供 workspace 根目录的静态文件，等价于 `python3 -m http.server`；
//  - 可对“可选刻度脚本”和反例夹具脚本注入延迟，复现题面中慢响应导致的阻塞对比；
//  - 仅供本机合成演示与自动化测试使用，只监听 127.0.0.1，不访问任何外部目标。
import http from 'node:http';
import { readFile } from 'node:fs/promises';
import { dirname, join, normalize, resolve, sep, extname } from 'node:path';
import { fileURLToPath } from 'node:url';

export const WORKSPACE_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml; charset=utf-8',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.ico': 'image/x-icon',
  '.map': 'application/json; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8',
};

export const DEFAULT_DELAY_PATTERNS = [
  /\/src\/scale-panel\.js(?:\?|$)/,
  /\/tests\/fixtures\/legacy-scale\.js(?:\?|$)/,
];

function parseCliArgs(argv) {
  const args = { port: Number(process.env.PORT) || 8123, delayMs: Number(process.env.SCALE_DELAY_MS) || 0, root: WORKSPACE_ROOT };
  for (const arg of argv.slice(2)) {
    if (arg.startsWith('--port=')) args.port = Number(arg.slice('--port='.length));
    else if (arg === '--port') args.port = NaN; // 由下一个参数处理（见下）
    else if (arg.startsWith('--delay-ms=')) args.delayMs = Number(arg.slice('--delay-ms='.length));
    else if (arg.startsWith('--root=')) args.root = resolve(arg.slice('--root='.length));
  }
  // 支持 `--port 8124` 形式
  const raw = argv.slice(2);
  for (let i = 0; i < raw.length; i += 1) {
    if (raw[i] === '--port' && raw[i + 1]) args.port = Number(raw[i + 1]);
    if (raw[i] === '--delay-ms' && raw[i + 1]) args.delayMs = Number(raw[i + 1]);
  }
  if (!Number.isFinite(args.port)) args.port = 8123;
  return args;
}

/**
 * 创建并启动静态服务器。
 * @param {object} [options]
 * @param {number} [options.port=8123] 传 0 由系统分配端口
 * @param {string} [options.root]
 * @param {number} [options.delayMs=0] 命中 delayPatterns 的资源延迟毫秒数
 * @param {RegExp[]} [options.delayPatterns]
 * @param {(line:string)=>void} [options.logger]
 */
export function createStaticServer(options = {}) {
  const root = resolve(options.root || WORKSPACE_ROOT);
  const delayMs = Number(options.delayMs ?? 0) || 0;
  const delayPatterns = options.delayPatterns || DEFAULT_DELAY_PATTERNS;
  const logger = options.logger === undefined ? (line) => console.log(line) : options.logger;
  const host = options.host || '127.0.0.1';
  const port = options.port ?? (Number(process.env.PORT) || 8123);

  const server = http.createServer(async (req, res) => {
    const startedAt = Date.now();
    const method = req.method || 'GET';
    try {
      const url = new URL(req.url || '/', `http://${host}`);
      let pathname;
      try {
        pathname = decodeURIComponent(url.pathname);
      } catch {
        pathname = url.pathname;
      }
      if (pathname === '/') pathname = '/index.html';

      const filePath = normalize(join(root, pathname));
      if (filePath !== root && !filePath.startsWith(root + sep)) {
        res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('403 Forbidden');
        logger(`${method} ${url.pathname} -> 403 path-escape`);
        return;
      }

      if (delayMs > 0 && delayPatterns.some((pattern) => pattern.test(pathname))) {
        await new Promise((resolveDelay) => setTimeout(resolveDelay, delayMs));
      }

      let data;
      try {
        data = await readFile(filePath);
      } catch {
        res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end(`404 Not Found: ${pathname}`);
        logger(`${method} ${url.pathname} -> 404 (${Date.now() - startedAt}ms)`);
        return;
      }

      const contentType = MIME_TYPES[extname(filePath).toLowerCase()] || 'application/octet-stream';
      res.writeHead(200, {
        'Content-Type': contentType,
        'Cache-Control': 'no-cache',
        'X-Content-Type-Options': 'nosniff',
      });
      res.end(data);
      logger(`${method} ${url.pathname} -> 200 ${data.length}B (${Date.now() - startedAt}ms)`);
    } catch (error) {
      if (!res.headersSent) res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('500 Internal Server Error');
      logger(`SERVER_ERROR ${error?.stack || error}`);
    }
  });

  return new Promise((resolveServer, rejectServer) => {
    server.once('error', rejectServer);
    server.listen(port, host, () => {
      const address = server.address();
      resolveServer({
        server,
        root,
        host,
        port: address.port,
        origin: `http://${host}:${address.port}`,
        delayMs,
        close: () => new Promise((resolveClose) => server.close(() => resolveClose())),
      });
    });
  });
}

const invokedPath = process.argv[1] ? resolve(process.argv[1]) : null;
const isMain = invokedPath && invokedPath === fileURLToPath(import.meta.url);

if (isMain) {
  const cli = parseCliArgs(process.argv);
  const instance = await createStaticServer(cli);
  console.log('');
  console.log('  场次就绪 · 本地静态服务已启动');
  console.log(`  根目录: ${instance.root}`);
  console.log(`  浏览器入口: ${instance.origin}/index.html`);
  console.log(`  刻度脚本延迟: ${instance.delayMs > 0 ? `${instance.delayMs}ms（复现慢响应）` : '关闭'}`);
  console.log('  按 Ctrl+C 停止');
  console.log('');

  const shutdown = async () => {
    await instance.close();
    process.exit(0);
  };
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
}
