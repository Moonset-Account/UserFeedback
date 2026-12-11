// 本地回执台服务器（零依赖，Node >= 20）。
// 同时提供：
//   1) 浏览器入口静态页面：/desk/private?seat=8（题面样例路径）
//   2) 两个登记收件端点的领取 API（印版端 / 匿名端）
//   3) 仅供本地核验的台账与重置接口
// 所有数据均为合成数据，只监听本机回环地址，不访问任何外部目标。

import http from 'node:http';
import { readFile } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import crypto from 'node:crypto';
import { ENDPOINTS, getEndpoint } from './endpoints.mjs';
import { Ledger } from './ledger.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const DEFAULT_PUBLIC_DIR = path.resolve(__dirname, '..', 'public');
const MAX_BODY_BYTES = 16 * 1024;

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
  '.png': 'image/png',
  '.txt': 'text/plain; charset=utf-8'
};

function sendJson(res, status, payload, extraHeaders = {}) {
  const body = JSON.stringify(payload);
  res.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'content-length': Buffer.byteLength(body),
    'x-content-type-options': 'nosniff',
    ...extraHeaders
  });
  res.end(body);
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    let settled = false;
    req.on('data', (chunk) => {
      if (settled) return;
      size += chunk.length;
      if (size > MAX_BODY_BYTES) {
        settled = true;
        req.pause();
        reject(Object.assign(new Error('body_too_large'), { code: 'BODY_TOO_LARGE' }));
        return;
      }
      chunks.push(chunk);
    });
    req.on('end', () => {
      if (!settled) {
        settled = true;
        resolve(Buffer.concat(chunks).toString('utf8'));
      }
    });
    req.on('error', (err) => {
      if (!settled) {
        settled = true;
        reject(err);
      }
    });
  });
}

function sanitizeText(value, field, max = 64) {
  if (value === undefined || value === null) return null;
  if (typeof value !== 'string') {
    const err = new Error(`${field}_must_be_string`);
    err.code = 'INVALID_FIELD';
    throw err;
  }
  const trimmed = value.trim();
  if (trimmed.length === 0) return null;
  if (trimmed.length > max || /[\u0000-\u001f\u007f]/.test(trimmed)) {
    const err = new Error(`${field}_invalid`);
    err.code = 'INVALID_FIELD';
    throw err;
  }
  return trimmed;
}

function normalizeSeat(value) {
  if (value === undefined || value === null || value === '') return null;
  let seat = value;
  if (typeof value === 'string') {
    if (!/^\d{1,4}$/.test(value.trim())) {
      const err = new Error('invalid_seat');
      err.code = 'INVALID_SEAT';
      throw err;
    }
    seat = Number(value.trim());
  }
  if (typeof seat !== 'number' || !Number.isInteger(seat) || seat < 1 || seat > 9999) {
    const err = new Error('invalid_seat');
    err.code = 'INVALID_SEAT';
    throw err;
  }
  return seat;
}

async function serveStatic(req, res, pathname, publicDir) {
  let relPath = pathname;
  // 题面样例入口：/desk/private 与 /desk/private/ 都返回预览页（URL 路径保持不变）。
  if (relPath === '/' || relPath === '/desk/private' || relPath === '/desk/private/') {
    relPath = '/index.html';
  }
  let decoded;
  try {
    decoded = decodeURIComponent(relPath);
  } catch {
    sendJson(res, 400, { ok: false, error: 'invalid_path_encoding' });
    return;
  }
  const filePath = path.normalize(path.join(publicDir, decoded));
  if (filePath !== publicDir && !filePath.startsWith(publicDir + path.sep)) {
    sendJson(res, 403, { ok: false, error: 'path_forbidden' });
    return;
  }
  if (!existsSync(filePath)) {
    sendJson(res, 404, { ok: false, error: 'not_found', path: pathname });
    return;
  }
  try {
    const data = await readFile(filePath);
    const ext = path.extname(filePath).toLowerCase();
    const headers = {
      'content-type': MIME[ext] || 'application/octet-stream',
      'x-content-type-options': 'nosniff',
      'content-length': data.length
    };
    if (ext === '.html') headers['cache-control'] = 'no-store';
    else headers['cache-control'] = 'public, max-age=60';
    res.writeHead(200, headers);
    res.end(data);
  } catch {
    sendJson(res, 500, { ok: false, error: 'static_read_failed' });
  }
}

export function createServer(options = {}) {
  const publicDir = options.publicDir || DEFAULT_PUBLIC_DIR;
  const ledger = options.ledger || new Ledger();

  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url || '/', 'http://localhost');
    const pathname = url.pathname;

    try {
      if (req.method === 'GET' && pathname === '/healthz') {
        sendJson(res, 200, { ok: true, service: 'receipt-desk-local', time: new Date().toISOString() });
        return;
      }

      if (req.method === 'GET' && pathname === '/api/registry') {
        sendJson(res, 200, { ok: true, endpoints: ENDPOINTS });
        return;
      }

      if (req.method === 'GET' && pathname === '/api/ledger') {
        sendJson(res, 200, { ok: true, ...ledger.snapshot() });
        return;
      }

      if (req.method === 'POST' && pathname === '/api/debug/reset') {
        ledger.reset();
        sendJson(res, 200, { ok: true, reset: true });
        return;
      }

      const claimMatch = pathname.match(/^\/api\/receipts\/(plate|anonymous)\/claim$/);
      if (claimMatch) {
        const endpoint = getEndpoint(claimMatch[1]);
        if (req.method !== 'POST') {
          res.setHeader('allow', 'POST');
          sendJson(res, 405, { ok: false, error: 'method_not_allowed', allow: 'POST' });
          return;
        }

        let rawBody;
        try {
          rawBody = await readBody(req);
        } catch (err) {
          if (err.code === 'BODY_TOO_LARGE') {
            sendJson(res, 413, { ok: false, error: 'body_too_large', maxBytes: MAX_BODY_BYTES }, { connection: 'close' });
            res.on('finish', () => req.destroy());
          } else {
            sendJson(res, 400, { ok: false, error: 'body_read_failed' });
          }
          return;
        }

        let payload;
        try {
          payload = rawBody ? JSON.parse(rawBody) : {};
        } catch {
          sendJson(res, 400, { ok: false, error: 'invalid_json' });
          return;
        }
        if (typeof payload !== 'object' || payload === null || Array.isArray(payload)) {
          sendJson(res, 400, { ok: false, error: 'invalid_payload' });
          return;
        }

        let claimId, draftId, seat;
        try {
          claimId = sanitizeText(payload.claimId, 'claimId', 64);
          if (claimId && !/^[A-Za-z0-9._-]{1,64}$/.test(claimId)) {
            const err = new Error('claimId_invalid');
            err.code = 'INVALID_FIELD';
            throw err;
          }
          draftId = sanitizeText(payload.draftId, 'draftId', 64);
          seat = normalizeSeat(payload.seat);
        } catch (err) {
          sendJson(res, 400, { ok: false, error: err.code === 'INVALID_SEAT' ? 'invalid_seat' : 'invalid_field', detail: err.message });
          return;
        }

        // 关键观察点：Node 会把浏览器实际发出的 Referer 原样放在 req.headers.referer。
        // 匿名端在 no-referrer 策略下该头不存在 => undefined => null。
        const rawReferer = typeof req.headers.referer === 'string' ? req.headers.referer : null;
        const host = req.headers.host || `localhost`;
        const expectedOrigin = `http://${host}/`;
        const contractMet = endpoint.id === 'plate'
          ? rawReferer === expectedOrigin
          : rawReferer === null;

        const record = ledger.add({
          at: new Date().toISOString(),
          kind: endpoint.id,
          endpointPath: endpoint.path,
          claimId,
          draftId,
          seat,
          referer: rawReferer
        });

        const receipt = {
          receiptId: `RCP-${endpoint.id.toUpperCase()}-${String(record.seq).padStart(4, '0')}-${crypto.randomBytes(3).toString('hex')}`,
          kind: endpoint.id,
          recipient: endpoint.name,
          endpointPath: endpoint.path,
          claimId: record.claimId,
          draftId: record.draftId,
          seat: record.seat,
          seq: record.seq,
          issuedAt: record.at,
          source: {
            referer: rawReferer,
            refererPresent: rawReferer !== null,
            contract: endpoint.refererContract,
            contractMet,
            expectedReferer: endpoint.refererContract === 'origin-with-trailing-slash' ? expectedOrigin : null
          }
        };

        // 直接签发回执：201，不做任何 3xx 重定向，不要求客户端补发。
        sendJson(res, 201, { ok: true, receipt });
        return;
      }

      if (pathname.startsWith('/api/')) {
        sendJson(res, 404, { ok: false, error: 'api_not_found', path: pathname });
        return;
      }

      if (req.method === 'GET' || req.method === 'HEAD') {
        await serveStatic(req, res, pathname, publicDir);
        return;
      }

      sendJson(res, 405, { ok: false, error: 'method_not_allowed' });
    } catch (err) {
      sendJson(res, 500, { ok: false, error: 'internal_error', detail: String(err && err.message || err) });
    }
  });

  return { server, ledger, publicDir };
}

function main() {
  const port = Number(process.env.PORT || 8787);
  const host = process.env.HOST || '127.0.0.1';
  const { server } = createServer();

  server.on('error', (err) => {
    if (err.code === 'EADDRINUSE') {
      console.error(`[receipt-desk] 端口 ${port} 已被占用，请改用 PORT=<其他端口> npm start`);
    } else {
      console.error('[receipt-desk] 服务器错误:', err);
    }
    process.exit(1);
  });

  server.listen(port, host, () => {
    const pageUrl = `http://${host === '0.0.0.0' ? 'localhost' : host}:${port}/desk/private?seat=8`;
    console.log('[receipt-desk] 本地回执台已启动（仅本机访问，全部为合成数据）');
    console.log(`[receipt-desk] 题面样例入口: ${pageUrl}`);
    console.log(`[receipt-desk] 台账接口: http://${host}:${port}/api/ledger`);
  });
}

if (process.argv[1] && pathToFileURL(path.resolve(process.argv[1])).href === import.meta.url) {
  main();
}
