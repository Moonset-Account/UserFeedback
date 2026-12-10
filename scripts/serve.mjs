// scripts/serve.mjs — 纯 Node 的 localhost 静态文件服务（零依赖、不联网）
import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { extname, join, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';
import { dirname } from 'node:path';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const port = Number(process.env.PORT || 8123);
const host = '127.0.0.1';

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
};

const server = createServer(async (req, res) => {
  try {
    const url = new URL(req.url, 'http://' + host);
    let pathname = decodeURIComponent(url.pathname);
    if (pathname === '/') pathname = '/index.html';
    const filePath = normalize(join(root, pathname));
    if (!filePath.startsWith(root)) {
      res.writeHead(403).end('forbidden');
      return;
    }
    const info = await stat(filePath);
    if (info.isDirectory()) {
      res.writeHead(404).end('not found');
      return;
    }
    const data = await readFile(filePath);
    res.writeHead(200, {
      'content-type': MIME[extname(filePath)] || 'application/octet-stream',
      'content-length': data.length,
      'cache-control': 'no-store', // 测试环境：确保每次冷开都产生真实网络响应
    });
    res.end(data);
  } catch {
    res.writeHead(404).end('not found');
  }
});

server.listen(port, host, () => {
  const base = `http://${host}:${port}/`;
  console.log('静态服务已启动（仅监听 localhost）:');
  console.log('  正面       ' + base + '#/front');
  console.log('  背面       ' + base + '#/back');
  console.log('  套印对照   ' + base + '#/overlay');
  console.log('  按 Ctrl+C 停止');
});
