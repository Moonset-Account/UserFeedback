// 最小静态文件服务，仅绑定 127.0.0.1，只服务工作区内文件。
// 用法：node server/serve.mjs [port]，默认 8123。
import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { extname, join, normalize, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { dirname } from 'node:path';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const port = Number(process.argv[2] || 8123);

const TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
};

const server = createServer(async (req, res) => {
  try {
    const url = new URL(req.url, 'http://127.0.0.1');
    let pathname = decodeURIComponent(url.pathname);
    if (pathname === '/') pathname = '/index.html';
    const filePath = normalize(join(root, pathname));
    // 防目录穿越：解析后的路径必须仍在 root 内
    if (filePath !== root && !filePath.startsWith(root + sep)) {
      res.writeHead(403); res.end('forbidden'); return;
    }
    const s = await stat(filePath);
    if (!s.isFile()) { res.writeHead(404); res.end('not found'); return; }
    const body = await readFile(filePath);
    res.writeHead(200, {
      'Content-Type': TYPES[extname(filePath)] || 'application/octet-stream',
      'Cache-Control': 'no-store',
    });
    res.end(body);
  } catch {
    res.writeHead(404); res.end('not found');
  }
});

server.listen(port, '127.0.0.1', () => {
  console.log(`serving ${root}`);
  console.log(`  demo:   http://127.0.0.1:${port}/index.html`);
  console.log(`  tests:  http://127.0.0.1:${port}/tests/browser.html`);
});
