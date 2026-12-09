/*!
 * 零依赖本地静态文件服务器（仅绑定 127.0.0.1，仅服务本工作区）。
 * 供 tools/serve.js 与 capture-stack / browser-test / verify 共用。
 */
const http = require('http');
const fs = require('fs');
const path = require('path');

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.map': 'application/json; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8',
  '.md': 'text/markdown; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon'
};

function createStaticHandler(root) {
  const rootResolved = path.resolve(root);
  return function handler(req, res) {
    try {
      const url = new URL(req.url, 'http://127.0.0.1');
      let pathname = decodeURIComponent(url.pathname);
      if (pathname === '/') pathname = '/web/index.html';
      const filePath = path.resolve(rootResolved, '.' + pathname);
      if (filePath !== rootResolved && !filePath.startsWith(rootResolved + path.sep)) {
        res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('403 Forbidden');
        return;
      }
      fs.stat(filePath, (err, stat) => {
        if (err || !stat.isFile()) {
          res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
          res.end('404 Not Found: ' + pathname);
          return;
        }
        const ext = path.extname(filePath).toLowerCase();
        res.writeHead(200, {
          'Content-Type': MIME[ext] || 'application/octet-stream',
          'Content-Length': stat.size,
          'Cache-Control': 'no-store'
        });
        fs.createReadStream(filePath).pipe(res);
      });
    } catch (e) {
      res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('500 ' + (e && e.message ? e.message : String(e)));
    }
  };
}

function startStaticServer(options) {
  options = options || {};
  const root = options.root || path.join(__dirname, '..');
  const host = options.host || '127.0.0.1';
  const port = Number(options.port || 0); // 0 = 由系统分配空闲端口
  const server = http.createServer(createStaticHandler(root));
  return new Promise((resolve, reject) => {
    server.on('error', reject);
    server.listen(port, host, () => {
      const addr = server.address();
      resolve({ server: server, host: host, port: addr.port, root: path.resolve(root), baseUrl: 'http://' + host + ':' + addr.port });
    });
  });
}

module.exports = { startStaticServer, createStaticHandler, MIME };
