/*
 * static-server.mjs — 零依赖本地静态文件服务，仅绑定 127.0.0.1。
 * 用法：node scripts/static-server.mjs [port]（默认 0 = 系统分配空闲端口）
 * 输出一行 SERVER_READY http://127.0.0.1:<port> 供脚本解析。
 */
import http from 'http';
import { readFile } from 'fs/promises';
import { extname, join, normalize, resolve, sep } from 'path';
import { fileURLToPath } from 'url';
import { dirname } from 'path';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PORT = Number(process.argv[2]) || 0;

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml'
};

const server = http.createServer(async (req, res) => {
  try {
    const urlPath = decodeURIComponent(new URL(req.url, 'http://127.0.0.1').pathname);
    let rel = normalize(urlPath).replace(/^(\.\.[/\\])+/, '');
    if (rel === '/' || rel.endsWith(sep)) rel += 'index.html';
    const filePath = join(ROOT, rel);

    // 路径越界防御：解析后的真实路径必须仍在 ROOT 内
    if (!filePath.startsWith(ROOT + sep) && filePath !== ROOT) {
      res.writeHead(403);
      res.end('Forbidden');
      return;
    }

    const data = await readFile(filePath);
    res.writeHead(200, {
      'Content-Type': MIME[extname(filePath)] || 'application/octet-stream',
      'Cache-Control': 'no-store'
    });
    res.end(data);
  } catch (err) {
    res.writeHead(err.code === 'ENOENT' ? 404 : 500);
    res.end(err.code === 'ENOENT' ? 'Not Found' : 'Server Error');
  }
});

server.listen(PORT, '127.0.0.1', () => {
  const address = server.address();
  console.log(`SERVER_READY http://127.0.0.1:${address.port}`);
});
