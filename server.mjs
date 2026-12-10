// 零依赖本地静态服务器：仅服务本工作区，.mjs 使用标准 JS MIME，
// 全部响应 no-store 以便重复“冷开”测量，identity 编码保证字节数即真实传输正文。
import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { extname, join, normalize, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { dirname } from 'node:path';

export const ROOT = dirname(fileURLToPath(import.meta.url));

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon'
};

// 独立的请求处理器，便于测试在同进程内挂到随机端口做真实 HTTP 回环核验。
export async function handleRequest(req, res) {
  try {
    const host = req.headers.host || '127.0.0.1';
    const url = new URL(req.url, `http://${host}`);
    let pathname = decodeURIComponent(url.pathname);
    if (pathname === '/') pathname = '/index.html';

    const safePath = normalize(join(ROOT, pathname));
    if (safePath !== ROOT && !safePath.startsWith(ROOT + sep)) {
      res.writeHead(403).end('forbidden');
      return;
    }
    const info = await stat(safePath);
    if (info.isDirectory()) {
      res.writeHead(404).end('not found');
      return;
    }
    const body = await readFile(safePath);
    res.writeHead(200, {
      'Content-Type': MIME[extname(safePath)] || 'application/octet-stream',
      'Content-Length': body.length,
      'Cache-Control': 'no-store',
      'Content-Encoding': 'identity'
    });
    res.end(body);
  } catch (err) {
    res.writeHead(err.code === 'ENOENT' ? 404 : 500, {
      'Content-Type': 'text/plain; charset=utf-8'
    });
    res.end(err.code === 'ENOENT' ? 'not found' : 'server error');
  }
}

export function createApp() {
  return createServer(handleRequest);
}

// 直接执行时才监听端口；被 import 时不产生副作用。
if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const PORT = Number(process.env.PORT || 8123);
  const HOST = '127.0.0.1';
  createApp().listen(PORT, HOST, () => {
    console.log(`本地静态服务: http://${HOST}:${PORT}/  (只读席)`);
    console.log(`制作席入口:     http://${HOST}:${PORT}/?mode=studio`);
  });
}
