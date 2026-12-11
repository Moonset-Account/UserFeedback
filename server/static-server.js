// 通用本地静态文件服务器（仅绑定 127.0.0.1，纯本地，无外部请求）。
// 安全要点：
// - 根目录在启动时 resolve 为绝对路径，每次请求都校验解析后的路径仍在根内；
// - 禁止符号链接越界（realpath 后再比对前缀）；
// - 无服务端模板、无代理、无凭据读取逻辑。
import http from 'node:http';
import { readFile, realpath, stat } from 'node:fs/promises';
import { join, normalize, resolve, sep } from 'node:path';

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8',
};

function send(res, status, body, contentType = 'text/plain; charset=utf-8') {
  res.writeHead(status, {
    'Content-Type': contentType,
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
    // 纯本地合成环境，允许内网站页面跨端口读取公开站响应做核验。
    'Access-Control-Allow-Origin': '*',
  });
  res.end(body);
}

export function createStaticServer(rootDir) {
  const root = resolve(rootDir);

  const server = http.createServer(async (req, res) => {
    try {
      const url = new URL(req.url, 'http://127.0.0.1');
      if (url.pathname === '/healthz') {
        send(res, 200, 'ok');
        return;
      }

      // 去掉前导 / 并做 normalize，再与根目录拼接，防止 ../ 穿越。
      const rel = decodeURIComponent(url.pathname).replace(/^\/+/, '');
      const requested = normalize(join(root, rel || 'index.html'));

      let real;
      try {
        real = await realpath(requested);
      } catch {
        send(res, 404, 'Not Found');
        return;
      }

      const rootReal = await realpath(root);
      if (real !== rootReal && !real.startsWith(rootReal + sep)) {
        send(res, 403, 'Forbidden');
        return;
      }

      const info = await stat(real).catch(() => null);
      if (!info || !info.isFile()) {
        send(res, 404, 'Not Found');
        return;
      }

      const dot = real.lastIndexOf('.');
      const ext = dot >= 0 ? real.slice(dot) : '';
      const data = await readFile(real);
      send(res, 200, data, MIME[ext] ?? 'application/octet-stream');
    } catch (err) {
      send(res, 500, `Internal Error: ${err.message}`);
    }
  });

  return { server, root };
}

export function listen(server, port) {
  return new Promise((resolveListen, rejectListen) => {
    server.once('error', rejectListen);
    server.listen(port, '127.0.0.1', () => {
      const address = server.address();
      resolveListen({ host: '127.0.0.1', port: address.port });
    });
  });
}
