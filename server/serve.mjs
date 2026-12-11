#!/usr/bin/env node
// 稿笺查看器本地核验服务（零依赖）：
//   1) 托管工作区静态文件（index.html / src / packages / fixtures）；
//   2) GET /stream/:docId 按题面节奏真实分块下发合成稿件（首块可只有 50 51，
//      第三字节延迟到达，正文多块），让 DevTools Network 与 CDP 能观测到真实分块；
//   3) GET /api/health、GET /api/requests、POST /api/reset 提供服务端请求台账。
// 仅绑定 127.0.0.1，只读取本工作区文件，不访问任何外部目标。

import http from 'node:http';
import { createReadStream, existsSync, statSync, mkdirSync, appendFileSync, writeFileSync } from 'node:fs';
import { dirname, join, normalize, resolve, extname } from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  getDoc,
  DOCS,
  EDGE_DOCS,
  PACKAGE_BYTES,
  buildPackage,
  encodeManuscript,
  planChunkSizes,
  planChunkDelays,
  sleep,
} from '../src/shared/protocol.js';

const ROOT = resolve(join(dirname(fileURLToPath(import.meta.url)), '..'));
const RESULTS_DIR = join(ROOT, 'test-results');
try { mkdirSync(RESULTS_DIR, { recursive: true }); } catch { /* ignore */ }
const JSONL = join(RESULTS_DIR, 'server-requests.jsonl');

// 自包含保障：若尚未运行 tools/build.mjs（例如直接 npm start），启动时补生成
// 两套定长阅读包与合成稿件，使浏览器入口开箱即用。
function ensureArtifacts() {
  const packagesDir = join(ROOT, 'packages');
  const fixturesDir = join(ROOT, 'fixtures');
  mkdirSync(packagesDir, { recursive: true });
  mkdirSync(fixturesDir, { recursive: true });
  for (const kind of ['A', 'B']) {
    const file = join(packagesDir, `reader-${kind.toLowerCase()}.pkg`);
    if (!existsSync(file) || statSync(file).size !== PACKAGE_BYTES[kind]) {
      writeFileSync(file, buildPackage(kind, PACKAGE_BYTES[kind]));
      console.log(`[ensure] 已生成 ${file}（${PACKAGE_BYTES[kind]} B）`);
    }
  }
  for (const doc of [...DOCS, ...EDGE_DOCS]) {
    const file = join(fixturesDir, `${doc.id}.ms`);
    if (!existsSync(file)) writeFileSync(file, encodeManuscript(doc));
  }
}

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.pkg': 'application/octet-stream',
  '.ms': 'application/octet-stream',
  '.bin': 'application/octet-stream',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
  '.md': 'text/markdown; charset=utf-8',
  '.map': 'application/json; charset=utf-8',
};

const requestLedger = [];
let requestSeq = 0;

function parsePort() {
  const arg = process.argv.find((a) => a.startsWith('--port='));
  if (arg) return Number(arg.split('=')[1]);
  const idx = process.argv.indexOf('--port');
  if (idx >= 0 && process.argv[idx + 1]) return Number(process.argv[idx + 1]);
  return Number(process.env.PORT || 8123);
}

function record(entry) {
  const row = { seq: ++requestSeq, at: new Date().toISOString(), ...entry };
  requestLedger.push(row);
  if (requestLedger.length > 500) requestLedger.shift();
  try { appendFileSync(JSONL, JSON.stringify(row) + '\n'); } catch { /* 日志失败不影响服务 */ }
  return row;
}

function sendJson(res, status, payload) {
  const body = JSON.stringify(payload);
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Content-Length': Buffer.byteLength(body),
    'Cache-Control': 'no-store',
  });
  res.end(body);
}

function safeStaticPath(pathname) {
  const decoded = decodeURIComponent(pathname.split('?')[0]);
  const normalized = normalize(decoded).replace(/^(\.\.[/\\])+/, '');
  const absolute = resolve(ROOT, '.' + (normalized.startsWith('/') ? normalized : `/${normalized}`));
  if (absolute !== ROOT && !absolute.startsWith(ROOT + '/') && !absolute.startsWith(ROOT + '\\')) return null;
  return absolute;
}

function serveStatic(req, res, pathname) {
  let filePath = safeStaticPath(pathname);
  if (pathname === '/' || pathname === '') filePath = join(ROOT, 'index.html');
  if (!filePath || !existsSync(filePath) || !statSync(filePath).isFile()) {
    record({ method: req.method, pathname, status: 404, bytes: 0, kind: 'static-miss' });
    sendJson(res, 404, { ok: false, error: 'not found', path: pathname });
    return;
  }
  const size = statSync(filePath).size;
  const type = MIME[extname(filePath).toLowerCase()] || 'application/octet-stream';
  const kind = pathname.includes('/packages/reader-a.pkg')
    ? 'package-A'
    : pathname.includes('/packages/reader-b.pkg')
      ? 'package-B'
      : pathname.includes('/fixtures/') ? 'fixture' : 'static';
  record({ method: req.method, pathname, status: 200, bytes: size, kind });

  res.writeHead(200, {
    'Content-Type': type,
    'Content-Length': size,
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
  });
  if (req.method === 'HEAD') {
    res.end();
    return;
  }
  const stream = createReadStream(filePath);
  stream.on('error', () => {
    if (!res.headersSent) res.writeHead(500);
    res.end('read error');
  });
  stream.pipe(res);
}

async function serveStream(req, res, docId, urlObj) {
  const doc = getDoc(docId);
  if (!doc) {
    record({ method: req.method, pathname: `/stream/${docId}`, status: 404, bytes: 0, kind: 'stream-unknown-doc' });
    sendJson(res, 404, { ok: false, error: `未知合成稿件: ${docId}` });
    return;
  }
  const bytes = encodeManuscript(doc);
  const options = {
    preset: urlObj.searchParams.get('preset') || 'prefix2',
    cuts: urlObj.searchParams.get('cuts') || undefined,
    hold: urlObj.searchParams.get('hold') ?? 500,
    step: urlObj.searchParams.get('step') ?? 70,
    chunk: urlObj.searchParams.get('chunk') ?? 48,
  };
  const sizes = planChunkSizes(bytes.length, options);
  const delays = planChunkDelays(sizes, options);
  const kindByte = doc.kindByte ?? (doc.kind === 'A' ? 0x41 : 0x42);

  res.writeHead(200, {
    'Content-Type': 'application/octet-stream',
    'Content-Length': bytes.length,
    'Cache-Control': 'no-store',
    'X-Schedule-Preset': options.preset,
    'X-Chunk-Count': String(sizes.length),
    'X-Doc-Kind-Byte': `0x${kindByte.toString(16).toUpperCase()}`,
  });

  let aborted = false;
  req.on('close', () => { aborted = true; });

  let offset = 0;
  let sent = 0;
  const startedAt = Date.now();
  try {
    for (let i = 0; i < sizes.length; i += 1) {
      if (aborted) break;
      if (delays[i] > 0) await sleep(delays[i]);
      if (aborted) break;
      const chunk = bytes.subarray(offset, offset + sizes[i]);
      offset += sizes[i];
      sent += chunk.length;
      // 背压：等待 drain
      if (!res.write(chunk)) {
        await new Promise((resolve) => res.once('drain', resolve));
      }
    }
    if (!aborted) res.end();
    record({
      method: req.method,
      pathname: `/stream/${docId}`,
      status: aborted ? 499 : 200,
      bytes: bytes.length,
      sentBytes: sent,
      chunks: sizes.length,
      schedule: options,
      elapsedMs: Date.now() - startedAt,
      kind: doc.kind === 'A' ? 'stream-A' : doc.kind === 'B' ? 'stream-B' : 'stream-edge',
      docId,
    });
  } catch (err) {
    record({ method: req.method, pathname: `/stream/${docId}`, status: 500, bytes: bytes.length, kind: 'stream-error', error: String(err && err.message ? err.message : err) });
    try { res.destroy(); } catch { /* noop */ }
  }
}

const server = http.createServer((req, res) => {
  const urlObj = new URL(req.url, `http://127.0.0.1`);
  const pathname = urlObj.pathname;

  if (req.method === 'GET' && pathname === '/api/health') {
    sendJson(res, 200, { ok: true, service: 'gaojian-local-server', root: ROOT, time: new Date().toISOString() });
    return;
  }
  if (req.method === 'GET' && pathname === '/favicon.ico') {
    res.writeHead(204, { 'Cache-Control': 'no-store' });
    res.end();
    return;
  }
  if (req.method === 'GET' && pathname === '/api/requests') {
    sendJson(res, 200, { ok: true, entries: requestLedger.slice(-200) });
    return;
  }
  if (req.method === 'POST' && pathname === '/api/reset') {
    requestLedger.length = 0;
    sendJson(res, 200, { ok: true, reset: true });
    return;
  }
  const streamMatch = pathname.match(/^\/stream\/([A-Za-z0-9_-]+)$/);
  if (req.method === 'GET' && streamMatch) {
    serveStream(req, res, streamMatch[1], urlObj);
    return;
  }
  if (req.method === 'GET' || req.method === 'HEAD') {
    serveStatic(req, res, pathname);
    return;
  }
  sendJson(res, 405, { ok: false, error: 'method not allowed' });
});

const port = parsePort();
ensureArtifacts();
server.on('error', (err) => {
  if (err.code === 'EADDRINUSE') {
    console.error(`端口 ${port} 已被占用：可使用 PORT=8124 npm start 或 node server/serve.mjs --port=8124`);
  } else {
    console.error('服务启动失败:', err);
  }
  process.exit(1);
});

server.listen(port, '127.0.0.1', () => {
  const actual = server.address().port;
  if (process.argv.includes('--port=0') || port === 0) {
    console.log(`GAOJIAN_SERVER_READY ${JSON.stringify({ port: actual, url: `http://127.0.0.1:${actual}/` })}`);
  } else {
    console.log('');
    console.log('  稿笺查看器本地服务已启动');
    console.log(`  浏览器入口 : http://127.0.0.1:${actual}/index.html`);
    console.log(`  健康检查   : http://127.0.0.1:${actual}/api/health`);
    console.log(`  请求台账   : http://127.0.0.1:${actual}/api/requests`);
    console.log('  仅绑定 127.0.0.1，Ctrl+C 停止');
    console.log('');
  }
});
