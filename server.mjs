// 本地 HTTP 静态服务 + 合成报告收集器（零第三方依赖，仅用 Node 内置模块）。
//   node server.mjs            # 默认 http://127.0.0.1:8123/web/index.html
//   PORT=8200 node server.mjs
// 也可以只用静态服务：python3 -m http.server 8123（此时 POST /api/reports 不可用，
// 公开页自检基于页面内 outbox，仍可核验载荷与零私有请求）。

import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.dirname(fileURLToPath(import.meta.url));
const DEFAULT_CAPTURE = path.join(ROOT, 'data', 'captured-reports.jsonl');
const PORT = Number(process.env.PORT || 8123);
const HOST = process.env.HOST || '127.0.0.1';
const MAX_BODY_BYTES = 64 * 1024;

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.map': 'application/json; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.ico': 'image/x-icon',
};

function safeResolveUrlPath(pathname) {
  // 统一以根目录为基准；'/' 映射到公开入口。
  const decoded = decodeURIComponent(pathname.split('?')[0]);
  const rel = decoded === '/' ? path.join('web', 'index.html') : decoded.replace(/^\/+/, '');
  const filePath = path.resolve(ROOT, rel);
  if (filePath !== ROOT && !filePath.startsWith(ROOT + path.sep)) {
    return null;
  }
  return filePath;
}

function sendJson(res, status, obj) {
  const body = JSON.stringify(obj);
  res.writeHead(status, { 'content-type': 'application/json; charset=utf-8', 'content-length': Buffer.byteLength(body) });
  res.end(body);
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    let size = 0;
    const chunks = [];
    req.on('data', (chunk) => {
      size += chunk.length;
      if (size > MAX_BODY_BYTES) {
        reject(new Error('payload too large'));
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')));
    req.on('error', reject);
  });
}

export function createServer(options = {}) {
  const captureFile = options.captureFile ?? DEFAULT_CAPTURE;
  const log = options.log ?? ((line) => console.log(line));

  return http.createServer(async (req, res) => {
    const started = Date.now();
    try {
      const url = new URL(req.url, `http://${req.headers.host || HOST}`);

      if (req.method === 'GET' && url.pathname === '/api/health') {
        sendJson(res, 200, { ok: true, service: 'thumb-diagnosis-local', root: ROOT });
        return;
      }

      if (req.method === 'POST' && url.pathname === '/api/reports') {
        const raw = await readBody(req);
        let report;
        try {
          report = JSON.parse(raw);
        } catch {
          sendJson(res, 400, { ok: false, error: 'invalid JSON' });
          return;
        }
        // 收集器只接受三字段最小报告；额外字段不写入（防御性数据最小化）。
        const minimal = { fp: report?.fp, entry: report?.entry, line: report?.line };
        if (typeof minimal.fp !== 'string' || typeof minimal.entry !== 'string' || !Number.isInteger(minimal.line)) {
          sendJson(res, 422, { ok: false, error: 'report must be {fp:string, entry:string, line:positive-integer}' });
          return;
        }
        fs.mkdirSync(path.dirname(captureFile), { recursive: true });
        const envelope = { receivedAt: new Date().toISOString(), report: minimal };
        fs.appendFileSync(captureFile, `${JSON.stringify(envelope)}\n`, 'utf8');
        log(`[collect] ${minimal.fp} ${minimal.entry}:${minimal.line} -> ${path.relative(ROOT, captureFile)}`);
        sendJson(res, 200, { ok: true, received: 1 });
        return;
      }

      if (req.method === 'GET' && url.pathname === '/api/captured') {
        if (!fs.existsSync(captureFile)) { sendJson(res, 200, { reports: [] }); return; }
        const lines = fs.readFileSync(captureFile, 'utf8').split('\n').filter(Boolean);
        const reports = lines.map((l) => JSON.parse(l));
        sendJson(res, 200, { reports });
        return;
      }

      if (req.method !== 'GET' && req.method !== 'HEAD') {
        sendJson(res, 405, { ok: false, error: 'method not allowed' });
        return;
      }

      const filePath = safeResolveUrlPath(url.pathname);
      if (!filePath) { sendJson(res, 403, { ok: false, error: 'forbidden' }); return; }

      let stat;
      try {
        stat = fs.statSync(filePath);
      } catch {
        sendJson(res, 404, { ok: false, error: 'not found', path: url.pathname });
        log(`[404] ${req.method} ${url.pathname}`);
        return;
      }
      if (stat.isDirectory()) {
        // 目录请求回退到 index.html（仅 web/ 下存在）。
        const indexPath = path.join(filePath, 'index.html');
        if (fs.existsSync(indexPath)) {
          serveFile(indexPath, res, req.method === 'HEAD', started, log);
        } else {
          sendJson(res, 404, { ok: false, error: 'directory has no index' });
        }
        return;
      }
      serveFile(filePath, res, req.method === 'HEAD', started, log);
    } catch (err) {
      sendJson(res, 500, { ok: false, error: String(err?.message ?? err) });
    }
  });
}

function serveFile(filePath, res, headOnly, started, log) {
  const ext = path.extname(filePath).toLowerCase();
  const mime = MIME[ext] || 'application/octet-stream';
  const data = fs.readFileSync(filePath);
  res.writeHead(200, {
    'content-type': mime,
    'content-length': data.length,
    'cache-control': 'no-store',
    'x-content-type-options': 'nosniff',
  });
  if (!headOnly) res.end(data);
  else res.end();
  log(`[200] ${path.relative(ROOT, filePath)} ${data.length}B ${Date.now() - started}ms`);
}

// 直接运行时监听；被测试/核验脚本 import 时只导出 createServer。
const invokedDirectly = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (invokedDirectly) {
  const server = createServer();
  server.listen(PORT, HOST, () => {
    console.log('════════════════════════════════════════════════════════');
    console.log('  缩略图指纹诊断 · 本地合成环境（零依赖）');
    console.log(`  公开预览 : http://${HOST}:${PORT}/web/index.html`);
    console.log(`  内部诊断 : http://${HOST}:${PORT}/internal/diagnostic.html`);
    console.log(`  收集落盘 : ${DEFAULT_CAPTURE}`);
    console.log('  Ctrl+C 停止');
    console.log('════════════════════════════════════════════════════════');
  });
}
