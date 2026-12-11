// 仅本地、仅静态文件的 HTTP 服务：node serve.mjs
// 绑定回环地址，不做任何代理、不上传、不访问外部目标。
import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { extname, join, normalize, resolve, sep } from 'node:path';
import { dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)));
const PORT = Number(process.env.PORT || 8123);
const HOST = '127.0.0.1';

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8',
  '.svg': 'image/svg+xml',
};

const server = createServer(async (req, res) => {
  try {
    // 在任何 URL 解析之前检查原始请求目标：new URL() 会先解码并折叠 %2e%2e。
    const requestTarget = req.url || '';
    const rawPathname = requestTarget.split('?')[0].split('#')[0];
    if (/%(?:2e|2f|5c)/i.test(rawPathname) || rawPathname.includes('\\')) {
      res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('403 Forbidden');
      return;
    }

    const url = new URL(requestTarget, `http://${HOST}`);
    let pathname = decodeURIComponent(url.pathname);
    if (pathname === '/') pathname = '/index.html';

    const filePath = normalize(join(ROOT, pathname));
    if (!filePath.startsWith(ROOT + sep) && filePath !== ROOT) {
      res.writeHead(403);
      res.end('403 Forbidden');
      return;
    }

    const info = await stat(filePath);
    if (info.isDirectory()) {
      res.writeHead(404);
      res.end('404 Not Found');
      return;
    }
    const data = await readFile(filePath);
    res.writeHead(200, {
      'Content-Type': MIME[extname(filePath)] || 'application/octet-stream',
      'Cache-Control': 'no-store',
    });
    res.end(data);
  } catch (err) {
    if (err.code === 'ENOENT') {
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('404 Not Found');
    } else {
      res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end(`500 ${err.message}`);
    }
  }
});

server.listen(PORT, HOST, () => {
  console.log(`本地静态服务：http://${HOST}:${PORT}/`);
  console.log(`  编辑页        http://${HOST}:${PORT}/index.html`);
  console.log(`  公开窗        http://${HOST}:${PORT}/public.html`);
  console.log(`  浏览器测试    http://${HOST}:${PORT}/browser-tests.html`);
});
