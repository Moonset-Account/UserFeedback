// 极简本地静态服务器：只监听 127.0.0.1，只允许读取白名单目录内的文件。
import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { extname, join, normalize, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(fileURLToPath(new URL('..', import.meta.url)));
const HOST = '127.0.0.1';
const PORT = Number(process.env.PORT || 8787);

// 只暴露页面实际需要的目录；测试脚本与工具链不对外。
const ALLOWED_DIRS = new Set(['/', '/js', '/css']);
const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
  '.txt': 'text/plain; charset=utf-8',
};

const SECURITY_HEADERS = {
  'Cache-Control': 'no-store',
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'no-referrer',
  'Content-Security-Policy':
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'none'; base-uri 'none'; form-action 'none'",
};

function safeResolve(urlPath) {
  // 去掉查询串和片段，解码，然后再做目录穿越拦截。
  let pathname = urlPath.split('?')[0].split('#')[0];
  try {
    pathname = decodeURIComponent(pathname);
  } catch {
    return null;
  }
  if (pathname.includes('\0')) return null;
  if (pathname === '/') pathname = '/index.html';
  if (!pathname.startsWith('/')) return null;
  const segments = pathname.split('/').filter(Boolean);
  if (segments.some((s) => s.includes('..') || s.includes('\\'))) return null;
  const dir = '/' + (segments.length > 1 ? segments.slice(0, -1).join('/') : '');
  if (!ALLOWED_DIRS.has(dir)) return null;
  const abs = normalize(join(ROOT, pathname));
  if (!abs.startsWith(ROOT + '/') && abs !== join(ROOT, 'index.html')) return null;
  // 根目录本身只暴露 index.html；包清单、脚本、测试与版本库均不对外。
  if (segments.length === 1 && segments[0] !== 'index.html') return null;
  return abs;
}

const server = createServer(async (req, res) => {
  const method = req.method || 'GET';
  if (method !== 'GET' && method !== 'HEAD') {
    res.writeHead(405, { ...SECURITY_HEADERS, Allow: 'GET, HEAD' });
    res.end('Method Not Allowed');
    return;
  }
  const abs = safeResolve(req.url || '/');
  if (!abs) {
    res.writeHead(404, SECURITY_HEADERS);
    res.end('Not Found');
    return;
  }
  try {
    const info = await stat(abs);
    if (!info.isFile()) throw new Error('not a file');
    const body = await readFile(abs);
    const type = MIME[extname(abs)] || 'application/octet-stream';
    res.writeHead(200, { ...SECURITY_HEADERS, 'Content-Type': type, 'Content-Length': body.length });
    res.end(method === 'HEAD' ? undefined : body);
  } catch {
    res.writeHead(404, SECURITY_HEADERS);
    res.end('Not Found');
  }
});

server.listen(PORT, HOST, () => {
  const address = server.address();
  console.log(`serving ${ROOT} at http://${address.address}:${address.port}/`);
});
