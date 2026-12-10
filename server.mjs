// 本地静态服务：提供双栏校样页与两份独立发布的主题包。
//
//   node server.mjs                     # 正常服务，http://localhost:8080
//   SLOW_DARK_MS=4000 node server.mjs   # 模拟“发布镜像上深色响应长时间不回来”
//   PORT=9000 node server.mjs           # 换端口
//
// 仅监听本机回环地址，只读 site/ 目录，不访问任何外部目标。
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { join, normalize, extname, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const ROOT = fileURLToPath(new URL('./site/', import.meta.url));

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
};

export function createStaticServer({ root = ROOT, slowDarkMs = 0, log = console.log } = {}) {
  return createServer(async (req, res) => {
    try {
      const url = new URL(req.url, 'http://localhost');
      let pathname = decodeURIComponent(url.pathname);
      if (pathname === '/') pathname = '/index.html';
      const file = normalize(join(root, pathname));
      if (file !== root && !file.startsWith(root.endsWith(sep) ? root : root + sep)) {
        res.writeHead(403, { 'content-type': 'text/plain; charset=utf-8' });
        res.end('forbidden');
        return;
      }
      const body = await readFile(file);
      // 仅深色包可被“按住”，模拟镜像迟迟不响应；其余资源照常即回
      const delay = slowDarkMs > 0 && pathname.endsWith('/themes/dark.css') ? slowDarkMs : 0;
      if (delay) await new Promise((r) => setTimeout(r, delay));
      res.writeHead(200, {
        'content-type': MIME[extname(file)] ?? 'application/octet-stream',
        'content-length': body.length,
        'cache-control': 'no-store',
      });
      res.end(body);
      log(`${req.method} ${pathname} -> 200 ${body.length}B${delay ? ` (held ${delay}ms)` : ''}`);
    } catch {
      res.writeHead(404, { 'content-type': 'text/plain; charset=utf-8' });
      res.end('not found');
    }
  });
}

const isMain = process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href;
if (isMain) {
  const port = Number(process.env.PORT || 8080);
  const slowDarkMs = Number(process.env.SLOW_DARK_MS || 0);
  const server = createStaticServer({ slowDarkMs });
  server.listen(port, '127.0.0.1', () => {
    console.log(`双栏校样已就绪: http://localhost:${port}/`);
    if (slowDarkMs) console.log(`深色镜像延迟模拟: ${slowDarkMs}ms（首屏不受影响）`);
  });
}
