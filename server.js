import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { buildPage, PAGE_SIZE, PAGE_COUNT, VOLUME_BYTES, verifyPage } from './public/page-bytes.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PUBLIC_DIR = path.join(__dirname, 'public');

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
};

const CORS = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Methods': 'GET, HEAD, OPTIONS',
  'Access-Control-Allow-Headers': 'Range, Content-Type',
};

function sendJson(res, status, body) {
  const payload = JSON.stringify(body);
  res.writeHead(status, { ...CORS, 'Content-Type': MIME['.json'], 'Content-Length': Buffer.byteLength(payload) });
  res.end(payload);
}

function parsePageQuery(url) {
  const volume = url.searchParams.get('volume') ?? '';
  const pageRaw = url.searchParams.get('page') ?? '';
  if (!/^[A-Za-z0-9._-]{1,8}$/.test(volume)) {
    return { error: 'volume 参数必须是 1..8 位 [A-Za-z0-9._-]' };
  }
  if (!/^\d{1,4}$/.test(pageRaw)) {
    return { error: 'page 参数必须是 0..9999 的整数' };
  }
  const pageNo = Number(pageRaw);
  if (pageNo >= PAGE_COUNT) {
    return { error: `page 超出图卷页数，合法范围 0..${PAGE_COUNT - 1}` };
  }
  return { volume, pageNo };
}

function parseDelay(url) {
  const raw = url.searchParams.get('delayMs');
  if (raw === null) return 0;
  const value = Number(raw);
  if (!Number.isFinite(value) || value < 0) return 0;
  return Math.min(Math.floor(value), 5000);
}

/**
 * 单页响应：一次只发 1024 字节，绝不预读整卷。
 * delayMs 仅供本地合成测试打乱返回次序，默认 0。
 */
function handlePage(req, res, url) {
  const parsed = parsePageQuery(url);
  if (parsed.error) {
    sendJson(res, 400, { error: parsed.error });
    return;
  }
  const { volume, pageNo } = parsed;
  const delay = parseDelay(url);
  const page = buildPage(volume, pageNo, PAGE_SIZE);
  const check = verifyPage(page, { volumeId: volume, pageNo, pageSize: PAGE_SIZE });

  const write = () => {
    if (res.writableEnded || res.destroyed) return;
    res.writeHead(200, {
      ...CORS,
      'Content-Type': 'application/octet-stream',
      'Content-Length': String(PAGE_SIZE),
      'Cache-Control': 'no-store',
      'X-Page-Volume': volume,
      'X-Page-No': String(pageNo),
      'X-Page-Size': String(PAGE_SIZE),
      'X-Page-Checksum': check.ok ? check.header.checksum : 'invalid',
    });
    res.end(Buffer.from(page));
  };

  if (delay > 0) {
    const timer = setTimeout(write, delay);
    req.on('close', () => clearTimeout(timer));
  } else {
    write();
  }
}

function handleMeta(res) {
  sendJson(res, 200, {
    pageSize: PAGE_SIZE,
    pageCount: PAGE_COUNT,
    volumeBytes: VOLUME_BYTES,
    volumes: ['A', 'B', 'C'],
    note: '每页按 (卷号, 页号) 独立生成；同卷同页逐字节一致，换卷必变',
  });
}

function safeResolve(pathname) {
  const clean = pathname.replace(/^\/+/, '');
  const target = path.join(PUBLIC_DIR, clean || 'index.html');
  if (!target.startsWith(PUBLIC_DIR)) return null;
  return target;
}

function serveStatic(req, res, url) {
  if (req.method !== 'GET' && req.method !== 'HEAD') {
    sendJson(res, 405, { error: '只支持 GET/HEAD' });
    return;
  }
  if (url.pathname === '/' || url.pathname === '/index.html') {
    return sendFile(res, path.join(PUBLIC_DIR, 'index.html'), req.method === 'HEAD');
  }
  const target = safeResolve(url.pathname);
  if (!target) {
    sendJson(res, 400, { error: '非法路径' });
    return;
  }
  sendFile(res, target, req.method === 'HEAD');
}

function sendFile(res, target, headOnly) {
  fs.readFile(target, (err, data) => {
    if (err) {
      sendJson(res, 404, { error: '文件不存在' });
      return;
    }
    const ext = path.extname(target);
    res.writeHead(200, {
      'Content-Type': MIME[ext] ?? 'application/octet-stream',
      'Content-Length': String(data.byteLength),
      'Cache-Control': 'no-cache',
    });
    res.end(headOnly ? undefined : data);
  });
}

export function createServer() {
  return http.createServer((req, res) => {
    const url = new URL(req.url, 'http://127.0.0.1');
    if (req.method === 'OPTIONS') {
      res.writeHead(204, CORS);
      res.end();
      return;
    }
    if (url.pathname === '/api/page') {
      handlePage(req, res, url);
      return;
    }
    if (url.pathname === '/api/meta') {
      handleMeta(res);
      return;
    }
    if (url.pathname === '/api/health') {
      sendJson(res, 200, { ok: true });
      return;
    }
    serveStatic(req, res, url);
  });
}

if (process.argv[1] && fileURLToPath(import.meta.url) === path.resolve(process.argv[1])) {
  const host = process.env.HOST || '127.0.0.1';
  const port = Number(process.env.PORT || 4173);
  const server = createServer();
  server.listen(port, host, () => {
    console.log(`图卷预览台已启动：http://${host}:${port}`);
    console.log(`合成图卷：每页 ${PAGE_SIZE} 字节，共 ${PAGE_COUNT} 页，整卷 ${VOLUME_BYTES} 字节`);
  });
}
