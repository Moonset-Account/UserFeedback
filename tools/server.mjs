// 零依赖本地静态服务器：仅绑定 127.0.0.1，禁止路径穿越，不访问任何外部地址。
import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { extname, join, normalize, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { dirname } from 'node:path';

const root = normalize(join(dirname(fileURLToPath(import.meta.url)), '..'));
const port = Number(process.env.PORT) || 8123;

const mime = {
  '.html': 'text/html; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
};

const server = createServer(async (req, res) => {
  try {
    const url = new URL(req.url, 'http://localhost');
    const decoded = decodeURIComponent(url.pathname);
    const requested = normalize(join(root, decoded === '/' ? 'index.html' : decoded));

    // 路径穿越防护：解析后的绝对路径必须仍在根目录内。
    if (requested !== root && !requested.startsWith(root + sep)) {
      res.writeHead(403);
      res.end('403 Forbidden');
      return;
    }

    const info = await stat(requested).catch(() => null);
    const filePath = info && info.isDirectory() ? join(requested, 'index.html') : requested;
    const data = await readFile(filePath);
    res.writeHead(200, {
      'Content-Type': mime[extname(filePath)] || 'application/octet-stream',
      // 本页无任何跨源需求，锁定为同源。
      'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; base-uri 'none'; form-action 'none'",
      'X-Content-Type-Options': 'nosniff',
      'Referrer-Policy': 'no-referrer',
    });
    res.end(data);
  } catch {
    res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
    res.end('404 Not Found');
  }
});

server.listen(port, '127.0.0.1', () => {
  console.log(`本地静态服务已启动：http://127.0.0.1:${port}/ （Ctrl+C 停止）`);
});
