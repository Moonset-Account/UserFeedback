// 测试专用：在 127.0.0.1 随机端口上提供 web/ 目录的真实 HTTP 静态服务，
// 并记录每个到达的请求路径，用于断言“实际网络传输了什么”。
import http from 'node:http';
import { readFile } from 'node:fs/promises';
import { dirname, extname, normalize, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const WEB_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..', 'web');

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8'
};

export async function startStaticServer({ port = 0 } = {}) {
  const requests = [];
  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url ?? '/', 'http://127.0.0.1');
    const pathname = decodeURIComponent(url.pathname);
    requests.push({ method: req.method, path: pathname, at: Date.now() });

    let pathOnly = pathname;
    if (pathOnly === '/') pathOnly = '/index.html';
    const rel = normalize(pathOnly.replace(/^\/+/, ''));
    const filePath = resolve(WEB_ROOT, rel);

    if (!filePath.startsWith(WEB_ROOT + '/') && filePath !== WEB_ROOT) {
      res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('403 Forbidden');
      return;
    }

    try {
      const data = await readFile(filePath);
      res.writeHead(200, {
        'Content-Type': MIME[extname(filePath)] ?? 'application/octet-stream',
        'Content-Length': data.length
      });
      res.end(data);
    } catch {
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end(`404 Not Found: ${pathname}`);
    }
  });

  await new Promise((resolveListen, rejectListen) => {
    server.once('error', rejectListen);
    server.listen(port, '127.0.0.1', resolveListen);
  });

  const address = server.address();
  return {
    server,
    requests,
    webRoot: WEB_ROOT,
    url: `http://127.0.0.1:${address.port}/`,
    stop: () => new Promise((resolveClose) => server.close(() => resolveClose()))
  };
}
