// 零依赖本地静态服务器：仅监听 127.0.0.1，只服务工作区根目录内文件。
import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { extname, join, normalize, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { dirname } from 'node:path';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PORT = Number(process.env.PORT || 8123);
const HOST = '127.0.0.1';

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml'
};

export function startServer(port = PORT) {
  const server = createServer(async (req, res) => {
    try {
      const url = new URL(req.url, `http://${HOST}`);
      let pathname = decodeURIComponent(url.pathname);
      if (pathname === '/') pathname = '/index.html';
      const filePath = normalize(join(ROOT, pathname));
      // 防目录穿越：解析后的路径必须仍在 ROOT 内
      if (filePath !== ROOT && !filePath.startsWith(ROOT + sep)) {
        res.writeHead(403).end('Forbidden');
        return;
      }
      const info = await stat(filePath);
      if (!info.isFile()) {
        res.writeHead(404).end('Not found');
        return;
      }
      const body = await readFile(filePath);
      res.writeHead(200, {
        'Content-Type': MIME[extname(filePath)] || 'application/octet-stream',
        'Cache-Control': 'no-store'
      });
      res.end(body);
    } catch (err) {
      if (err && err.code === 'ENOENT') {
        res.writeHead(404).end('Not found');
      } else {
        res.writeHead(500).end('Server error');
      }
    }
  });

  return new Promise((resolve, reject) => {
    server.on('error', reject);
    server.listen(port, HOST, () => resolve({
      server,
      url: `http://${HOST}:${server.address().port}`,
      close: () => new Promise((r) => server.close(r))
    }));
  });
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const started = await startServer();
  console.log(`静态服务已启动（仅本机）: ${started.url}`);
  console.log(`  试映页入口: ${started.url}/index.html`);
  console.log(`  测试运行器: ${started.url}/tests/runner.html`);
  console.log('按 Ctrl+C 停止。');
}
