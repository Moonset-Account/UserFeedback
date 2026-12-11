// 席位服务（制作席 / 普通读者席）。
// 两个席位都不复制图片：/frame.png 在服务端向素材源回源（按修订缓存 + 单飞），
// 再把同一张合成 PNG 原样发给浏览器。
//
// 关键差异（Resource Timing 约定）：
// - studio（获准诊断的制作席）响应带 `Timing-Allow-Origin: *`，
//   跨源核验页可以读到真实 responseStart 与 encodedBodySize/decodedBodySize；
// - reader（普通读者席）不发送 Timing-Allow-Origin，
//   跨源观察者拿到的 responseStart 与正文长度字段全部被浏览器置 0，
//   但 <img> 照常解码出 2px 宽图像。
import http from 'node:http';
import path from 'node:path';
import { readPngDimensions } from '../lib/png.mjs';
import { createServer, sendJson, createStaticHandler } from './http-util.mjs';

function fetchSourceAsset(sourceBase, rev, timeoutMs = 5000) {
  return new Promise((resolve, reject) => {
    const req = http.get(`${sourceBase}/media/frame.png`, {
      timeout: timeoutMs,
      headers: { Accept: 'image/png' }, // 不转发任何浏览器请求头/凭据，数据最小化
    }, (upstream) => {
      if (upstream.statusCode !== 200) {
        upstream.resume();
        reject(new Error(`素材源返回 ${upstream.statusCode}（修订 ${rev}）`));
        return;
      }
      const chunks = [];
      upstream.on('data', (chunk) => chunks.push(chunk));
      upstream.on('end', () => {
        const buf = Buffer.concat(chunks);
        try {
          const dims = readPngDimensions(buf);
          if (dims.width !== 2) throw new Error(`回源 PNG 宽度为 ${dims.width}，违反 2px 约定`);
          resolve({ buf, revisionHeader: upstream.headers['x-asset-revision'] });
        } catch (err) {
          reject(err);
        }
      });
      upstream.on('error', reject);
    });
    req.on('timeout', () => {
      req.destroy(new Error('回源素材超时'));
    });
    req.on('error', reject);
  });
}

export function createSeatServer({ role, taoEnabled, state, webDir, host = '127.0.0.1', port, sourceBase }) {
  if (role !== 'studio' && role !== 'reader') throw new Error(`未知席位角色: ${role}`);
  const serveWeb = createStaticHandler(webDir, { indexFile: role === 'studio' ? 'studio.html' : 'reader.html' });

  async function getAssetForRevision(rev) {
    const cached = state.seatCache[role].get(rev);
    if (cached) return cached;
    const inflight = state.inflight[role].get(rev);
    if (inflight) return inflight;

    const promise = (async () => {
      const { buf } = await fetchSourceAsset(sourceBase, rev);
      state.seatUpstreamHits[role][rev] += 1;
      state.seatCache[role].set(rev, buf);
      state.inflight[role].delete(rev);
      return buf;
    })();
    state.inflight[role].set(rev, promise);
    return promise;
  }

  const server = createServer(async (req, res, pathname) => {
    if (req.method === 'GET' && pathname === '/health') {
      sendJson(res, 200, { role, host, port, taoEnabled, revision: state.revision });
      return;
    }

    if (req.method === 'GET' && pathname === '/api/state') {
      sendJson(res, 200, {
        role,
        seatName: role === 'studio' ? '制作席（获准诊断）' : '普通读者席',
        host,
        port,
        assetName: 'frame.png',
        assetPath: '/frame.png',
        sourceBase,
        timingAllowOrigin: taoEnabled ? '*' : null,
        revision: state.revision,
      });
      return;
    }

    if (req.method === 'GET' && pathname === '/api/quota') {
      sendJson(res, 200, {
        role,
        revision: state.revision,
        browserHits: { ...state.seatBrowserHits[role] },
        upstreamHits: { ...state.seatUpstreamHits[role] },
        cachedRevisions: [...state.seatCache[role].keys()],
      });
      return;
    }

    if (req.method === 'GET' && pathname === '/frame.png') {
      const rev = state.revision;
      // 每席每版的浏览器素材请求计数（配额核验依据）。
      state.seatBrowserHits[role][rev] += 1;
      try {
        const png = await getAssetForRevision(rev);
        const headers = {
          'Content-Type': 'image/png',
          'Content-Length': png.length,
          'Cache-Control': 'no-store',
          'X-Seat-Role': role,
          'X-Asset-Revision': String(rev),
          'X-Asset-Width': '2',
          'X-Seat-Bytes': String(png.length),
        };
        // 仅获准诊断的制作席放行跨源资源计时；普通席刻意不发送该头。
        if (taoEnabled) headers['Timing-Allow-Origin'] = '*';
        res.writeHead(200, headers);
        res.end(png);
      } catch (err) {
        sendJson(res, 502, { role, error: `席位回源失败: ${err.message}` });
      }
      return;
    }

    // 席位自带的简易看图页与静态资源（仅白名单目录内文件）。
    if (req.method === 'GET') {
      const allowed = new Set([
        '/', '/studio.html', '/reader.html', '/seat.html',
        '/seat.js', '/seat.css', '/styles.css', '/app.js', '/index.html',
        '/favicon.ico',
      ]);
      if (allowed.has(pathname)) {
        await serveWeb(req, res, pathname);
        return;
      }
    }

    sendJson(res, 404, { role, error: `席位无此路径: ${req.method} ${pathname}` });
  });

  return {
    server,
    role,
    host,
    port,
    listen: () => new Promise((resolve, reject) => {
      server.once('error', reject);
      server.listen(port, host, () => {
        server.off('error', reject);
        resolve(server);
      });
    }),
    // 供测试/运维在不经过 HTTP 的情况下查看代理状态。
    _assetPath: path.join(webDir, role === 'studio' ? 'studio.html' : 'reader.html'),
  };
}
