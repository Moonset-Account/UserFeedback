/**
 * 色票检索页 —— 零依赖本地 HTTP 服务。
 *
 * 运行：node server.js            （默认 http://127.0.0.1:8123 ，可用 PORT 覆盖）
 *
 * 职责：
 *  1. 以静态 HTTP 方式提供 public/ 下的浏览器入口（index.html / js / css）。
 *  2. 提供轻量索引 API：GET /api/index?page=<n>，每页 7 条，仅含元数据，不含任何图像 URL。
 *  3. 提供缩略图：GET /thumbs/card-<卡号>.svg —— 每个响应严格 4096 字节（4 KiB）的合法 SVG。
 *  4. 内置真实响应计数（服务端地面真值）：GET /__stats，POST /__reset。
 *
 * 仅监听 127.0.0.1，只使用合成数据，不访问任何外部目标。
 */

import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  CATALOG,
  PAGE_SIZE,
  PAGE_COUNT,
  THUMB_BYTES,
  pageEntries,
  buildThumbSvg,
  thumbUrl,
} from './public/js/core.js';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const PUBLIC_DIR = path.join(HERE, 'public');
const THUMB_DIR = path.join(PUBLIC_DIR, 'thumbs');
const DEFAULT_PORT = Number(process.env.PORT || 8123);
const HOST = process.env.HOST || '127.0.0.1';

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml; charset=utf-8',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
  '.txt': 'text/plain; charset=utf-8',
};

/** 跨场景共享的计数（测试通过 POST /__reset 或 resetStats() 清零）。 */
const stats = {
  startedAt: new Date().toISOString(),
  indexRequests: 0,
  indexPages: [], // 按到达顺序记录的索引页号
  thumbResponses: 0,
  thumbByCard: {}, // cardNo -> 实际响应次数
  events: [], // 最近事件环形记录，便于排查
};

const EVENT_LIMIT = 500;

function recordEvent(ev) {
  stats.events.push({ t: Date.now(), ...ev });
  if (stats.events.length > EVENT_LIMIT) stats.events.shift();
}

export function resetStats() {
  stats.indexRequests = 0;
  stats.indexPages = [];
  stats.thumbResponses = 0;
  stats.thumbByCard = {};
  stats.events = [];
  stats.startedAt = new Date().toISOString();
}

export function getStats() {
  return {
    ...stats,
    indexPages: [...stats.indexPages],
    thumbByCard: { ...stats.thumbByCard },
    events: [...stats.events],
  };
}

function sendJson(res, status, payload, extraHeaders = {}) {
  const body = JSON.stringify(payload);
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Content-Length': Buffer.byteLength(body),
    'Cache-Control': 'no-store',
    ...extraHeaders,
  });
  res.end(body);
}

function serveStatic(req, res, pathname) {
  let rel = decodeURIComponent(pathname);
  if (rel === '/') rel = '/index.html';
  // 防路径穿越：解析后必须仍在 PUBLIC_DIR 内。
  const filePath = path.normalize(path.join(PUBLIC_DIR, rel));
  if (!filePath.startsWith(PUBLIC_DIR + path.sep) && filePath !== PUBLIC_DIR) {
    sendJson(res, 403, { error: 'forbidden' });
    return;
  }
  fs.stat(filePath, (err, st) => {
    if (err || !st.isFile()) {
      sendJson(res, 404, { error: 'not_found', path: pathname });
      return;
    }
    const ext = path.extname(filePath).toLowerCase();
    res.writeHead(200, {
      'Content-Type': MIME[ext] || 'application/octet-stream',
      'Content-Length': st.size,
      'Cache-Control': ext === '.html' || ext === '.js' || ext === '.css' ? 'no-cache' : 'no-store',
    });
    fs.createReadStream(filePath).on('error', () => {
      if (!res.headersSent) sendJson(res, 500, { error: 'read_failed' });
      else res.destroy();
    }).pipe(res);
  });
}

function handleIndexApi(req, res, url) {
  const rawPage = url.searchParams.get('page');
  const page = rawPage === null ? NaN : Number(rawPage);
  stats.indexRequests += 1;
  if (!Number.isInteger(page) || page < 0) {
    recordEvent({ kind: 'index', page: rawPage, status: 400 });
    sendJson(res, 400, { error: 'bad_page', page: rawPage, pageSize: PAGE_SIZE });
    return;
  }
  if (page >= PAGE_COUNT) {
    recordEvent({ kind: 'index', page, status: 404 });
    sendJson(res, 404, {
      error: 'page_out_of_range',
      page,
      pageCount: PAGE_COUNT,
      pageSize: PAGE_SIZE,
    });
    return;
  }
  stats.indexPages.push(page);
  const entries = pageEntries(page);
  recordEvent({ kind: 'index', page, status: 200, entries: entries.length });
  if (process.env.SWATCH_LOG === '1') {
    console.log(`[index] GET /api/index?page=${page} -> 200 (${entries.length} 条)`);
  }
  sendJson(res, 200, {
    page,
    pageSize: PAGE_SIZE,
    pageCount: PAGE_COUNT,
    thumbBytes: THUMB_BYTES,
    entries,
  });
}

function handleThumb(req, res, pathname) {
  const m = /^\/thumbs\/card-(\d+)\.svg$/.exec(pathname);
  if (!m) {
    sendJson(res, 404, { error: 'thumb_not_found', path: pathname });
    return;
  }
  const cardNo = Number(m[1]);
  const entry = CATALOG.find((c) => c.cardNo === cardNo);
  if (!entry) {
    recordEvent({ kind: 'thumb', cardNo, status: 404 });
    sendJson(res, 404, { error: 'card_not_found', cardNo });
    return;
  }

  // 优先使用 tools/make-thumbnails.mjs 落盘的等长文件；否则现场生成精确 4096 字节 SVG。
  const filePath = path.join(THUMB_DIR, `card-${cardNo}.svg`);
  const sendSvg = (svg, source) => {
    const body = Buffer.from(svg, 'utf8');
    if (body.length !== THUMB_BYTES) {
      // 不应发生：构造器与生成器都保证 4096。
      sendJson(res, 500, { error: 'thumb_size_mismatch', bytes: body.length });
      return;
    }
    stats.thumbResponses += 1;
    stats.thumbByCard[cardNo] = (stats.thumbByCard[cardNo] || 0) + 1;
    recordEvent({ kind: 'thumb', cardNo, status: 200, bytes: body.length, source });
    if (process.env.SWATCH_LOG === '1') {
      console.log(`[thumb] GET ${thumbUrl(cardNo)} -> 200 ${body.length}B (${source})`);
    }
    res.writeHead(200, {
      'Content-Type': 'image/svg+xml; charset=utf-8',
      'Content-Length': body.length,
      'Cache-Control': 'no-store',
      'X-Thumb-Bytes': String(THUMB_BYTES),
    });
    res.end(body);
  };

  fs.readFile(filePath, (err, data) => {
    if (!err && data.length === THUMB_BYTES) {
      sendSvg(data.toString('utf8'), 'file');
    } else {
      sendSvg(buildThumbSvg(entry, THUMB_BYTES), 'generated');
    }
  });
}

export function createServer() {
  return http.createServer((req, res) => {
    // 兜底：任何路由异常都返回 500，绝不让请求挂起或拖垮测试进程。
    try {
      dispatch(req, res);
    } catch (err) {
      console.error('[server] 请求处理异常:', err);
      if (!res.headersSent) sendJson(res, 500, { error: 'internal_error', message: String(err?.message || err) });
      else res.destroy();
    }
  });
}

function dispatch(req, res) {
  const url = new URL(req.url, `http://${HOST}:${DEFAULT_PORT}`);
  const { pathname } = url;

    if (req.method === 'GET' && pathname === '/__health') {
      sendJson(res, 200, {
        ok: true,
        pageSize: PAGE_SIZE,
        pageCount: PAGE_COUNT,
        cardCount: CATALOG.length,
        thumbBytes: THUMB_BYTES,
      });
      return;
    }
    if (req.method === 'GET' && pathname === '/__stats') {
      sendJson(res, 200, getStats());
      return;
    }
    if (req.method === 'POST' && pathname === '/__reset') {
      resetStats();
      sendJson(res, 200, { ok: true });
      return;
    }
    if (req.method === 'GET' && pathname === '/api/catalog') {
      sendJson(res, 200, {
        pageSize: PAGE_SIZE,
        pageCount: PAGE_COUNT,
        thumbBytes: THUMB_BYTES,
        cards: CATALOG,
      });
      return;
    }
    if (req.method === 'GET' && pathname === '/api/index') {
      handleIndexApi(req, res, url);
      return;
    }
    if (req.method === 'GET' && pathname.startsWith('/thumbs/')) {
      handleThumb(req, res, pathname);
      return;
    }
    if (req.method === 'GET' || req.method === 'HEAD') {
      serveStatic(req, res, pathname);
      return;
    }
    sendJson(res, 405, { error: 'method_not_allowed' });
}

export function startServer({ port = DEFAULT_PORT, host = HOST, silent = false } = {}) {
  const server = createServer();
  // 跟踪活动连接，测试结束时可立即销毁空闲 keep-alive 套接字，避免进程挂起。
  const sockets = new Set();
  server.on('connection', (socket) => {
    sockets.add(socket);
    socket.on('close', () => sockets.delete(socket));
  });
  return new Promise((resolve, reject) => {
    server.on('error', reject);
    server.listen(port, host, () => {
      const address = server.address();
      const actualPort = typeof address === 'object' && address ? address.port : port;
      const baseUrl = `http://${host === '0.0.0.0' ? '127.0.0.1' : host}:${actualPort}`;
      if (!silent) {
        console.log('');
        console.log('  色票检索页本地服务已启动');
        console.log(`  浏览器入口: ${baseUrl}/`);
        console.log(`  健康检查:   ${baseUrl}/__health`);
        console.log(`  计数面板:   ${baseUrl}/__stats  (POST /__reset 清零)`);
        console.log('  仅监听本机回环地址，使用合成数据；Ctrl+C 停止。');
        console.log('');
      }
      resolve({
        server,
        port: actualPort,
        host,
        baseUrl,
        close: () =>
          new Promise((r) => {
            server.close(() => r());
            for (const socket of sockets) socket.destroy();
            // 兜底：无论回调是否触发都在 1s 后 resolve（测试进程不应被套接字拖住）。
            setTimeout(r, 1000).unref?.();
          }),
      });
    });
  });
}

// 直接 `node server.js` 时启动；被测试 import 时不监听端口。
const invokedPath = process.argv[1] ? path.resolve(process.argv[1]) : '';
if (invokedPath === fileURLToPath(import.meta.url)) {
  startServer().catch((err) => {
    console.error('服务启动失败:', err);
    process.exit(1);
  });
}
