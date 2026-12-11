// 素材源：三个 HTTP 来源之一。
// 唯一持有合成 PNG 实体；同名路径 /media/frame.png 在修订切换后返回新字节，
// 但宽度始终为 2px。席位通过服务端代理取图，不在各席复制图片文件。
import { revisionPng, revisionSpec, REVISION_IDS, readPngDimensions } from '../lib/png.mjs';
import { createServer, sendJson, readJsonBody } from './http-util.mjs';

export function createSourceServer({ state, host = '127.0.0.1', port = 9201 }) {
  const server = createServer(async (req, res, pathname) => {
    if (req.method === 'GET' && pathname === '/health') {
      sendJson(res, 200, { role: 'source', host, port, revision: state.revision });
      return;
    }

    if (req.method === 'GET' && pathname === '/control/state') {
      sendJson(res, 200, {
        role: 'source',
        host,
        port,
        assetPath: '/media/frame.png',
        revisions: REVISION_IDS.map((rev) => ({ ...revisionSpec(rev), bytes: revisionPng(rev).length })),
        ...state.snapshot(),
      });
      return;
    }

    if (req.method === 'POST' && pathname === '/control/revision') {
      const body = await readJsonBody(req);
      try {
        const rev = state.setRevision(body.rev);
        sendJson(res, 200, { ok: true, revision: rev, state: state.snapshot() });
      } catch (err) {
        sendJson(res, err.statusCode || 400, { ok: false, error: err.message });
      }
      return;
    }

    if (req.method === 'POST' && pathname === '/control/reset') {
      const body = await readJsonBody(req).catch(() => ({}));
      sendJson(res, 200, { ok: true, state: state.resetCounters({ keepRevision: Boolean(body.keepRevision) }) });
      return;
    }

    if (req.method === 'GET' && pathname === '/media/frame.png') {
      const rev = state.revision;
      state.sourceAssetHits[rev] += 1;
      const png = revisionPng(rev);
      // 防御性自检：出库字节必须是 2px 宽 PNG。
      const dims = readPngDimensions(png);
      if (dims.width !== 2) {
        sendJson(res, 500, { error: `素材宽度约定被破坏: ${dims.width}` });
        return;
      }
      res.writeHead(200, {
        'Content-Type': 'image/png',
        'Content-Length': png.length,
        'Cache-Control': 'no-store',
        'X-Asset-Revision': String(rev),
        'X-Asset-Width': '2',
        'X-Source-Role': 'material-source',
      });
      res.end(png);
      return;
    }

    sendJson(res, 404, { error: `素材源无此路径: ${req.method} ${pathname}` });
  });

  return { server, host, port, listen: () => new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(port, host, () => {
      server.off('error', reject);
      resolve(server);
    });
  }) };
}
