// 浏览器入口的纯静态服务（也可以直接用 `python3 -m http.server` 托管 web/）。
import { createServer, createStaticHandler } from './http-util.mjs';
import { sendJson } from './http-util.mjs';

export function createPortalServer({ webDir, host = '127.0.0.1', port = 9200 }) {
  const serveWeb = createStaticHandler(webDir, { indexFile: 'index.html' });
  const server = createServer(async (req, res, pathname) => {
    if (req.method === 'GET' && pathname === '/health') {
      sendJson(res, 200, { role: 'portal-static', host, port, entry: '/index.html' });
      return;
    }
    if (req.method === 'GET') {
      await serveWeb(req, res, pathname);
      return;
    }
    sendJson(res, 405, { error: 'Method Not Allowed' });
  });

  return {
    server,
    host,
    port,
    listen: () => new Promise((resolve, reject) => {
      server.once('error', reject);
      server.listen(port, host, () => {
        server.off('error', reject);
        resolve(server);
      });
    }),
  };
}
