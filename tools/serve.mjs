#!/usr/bin/env node
/* 本地静态服务：只监听 127.0.0.1，服务 site/ 目录；额外提供可选的“慢速地址”控制面，
 * 用来真实验证旧地址仍在慢速返回时陈旧响应会被丢弃。不访问外网、不读凭据。
 *
 * 用法：
 *   node tools/serve.mjs [--port 8787] [--site site]
 *   node tools/serve.mjs --port 0        # 随机端口，启动后打印实际端口
 *
 * 控制面（仅本机）：
 *   GET  /__control/state          查看延迟规则与请求台账
 *   POST /__control/delay          {"match":"c5d6e7f8-0711","ms":1500} 设置慢速地址；{"clear":true} 清空
 *   GET  /__control/log?clear=1    读取（并可选清空）服务端请求台账
 *   POST /__control/reset          清空台账与延迟规则
 */
import http from 'node:http';
import fs from 'node:fs';
import fsp from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const DEFAULT_SITE = path.resolve(HERE, '..', 'site');

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.txt': 'text/plain; charset=utf-8',
  '.ico': 'image/x-icon',
  '.png': 'image/png',
};

function parseArgs(argv) {
  const out = { port: 8787, site: DEFAULT_SITE };
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--port') out.port = Number(argv[++i]);
    else if (argv[i] === '--site') out.site = path.resolve(argv[++i]);
  }
  return out;
}

function json(res, status, body) {
  const buf = Buffer.from(JSON.stringify(body, null, 2) + '\n', 'utf8');
  res.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'content-length': String(buf.length),
    'cache-control': 'no-store',
  });
  res.end(buf);
}

function readBody(req, limit = 64 * 1024) {
  return new Promise((resolve, reject) => {
    let size = 0;
    const chunks = [];
    req.on('data', (c) => {
      size += c.length;
      if (size > limit) {
        reject(new Error('请求体过大'));
        req.destroy();
        return;
      }
      chunks.push(c);
    });
    req.on('end', () => {
      if (!chunks.length) return resolve(null);
      try { resolve(JSON.parse(Buffer.concat(chunks).toString('utf8'))); }
      catch (e) { reject(new Error('请求体不是合法 JSON')); }
    });
    req.on('error', reject);
  });
}

function safeResolve(root, pathname) {
  let decoded;
  try { decoded = decodeURIComponent(pathname); } catch (e) { return null; }
  if (decoded.includes('\0')) return null;
  const rel = decoded.replace(/^\/+/, '');
  const abs = path.resolve(root, rel);
  const rootWithSep = root.endsWith(path.sep) ? root : root + path.sep;
  if (abs !== root && !abs.startsWith(rootWithSep)) return null;
  return abs;
}

export function createServer(options = {}) {
  const siteRoot = path.resolve(options.site || DEFAULT_SITE);
  const delays = new Map(); // match 子串 -> 毫秒
  const log = [];
  const maxLog = 5000;
  const sockets = new Set();
  const controlEnabled = options.control !== false;

  function logRequest(entry) {
    log.push(entry);
    if (log.length > maxLog) log.shift();
  }

  function delayFor(pathname) {
    let ms = 0;
    for (const [match, value] of delays) {
      if (pathname.includes(match)) ms = Math.max(ms, value);
    }
    return ms;
  }

  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url || '/', 'http://127.0.0.1');
    const pathname = url.pathname;

    if (controlEnabled && pathname.startsWith('/__control/')) {
      try {
        if (pathname === '/__control/state' && req.method === 'GET') {
          return json(res, 200, { delays: Object.fromEntries(delays), log: log.slice(-400), count: log.length });
        }
        if (pathname === '/__control/delay' && req.method === 'POST') {
          const body = await readBody(req);
          if (!body || typeof body !== 'object') return json(res, 400, { error: '需要 JSON 请求体' });
          if (body.clear) delays.clear();
          if (typeof body.match === 'string' && body.match) {
            const ms = Number(body.ms);
            if (!isFinite(ms) || ms < 0 || ms > 60000) return json(res, 400, { error: 'ms 必须在 0..60000' });
            if (ms === 0) delays.delete(body.match);
            else delays.set(body.match, ms);
          }
          return json(res, 200, { delays: Object.fromEntries(delays) });
        }
        if (pathname === '/__control/log' && req.method === 'GET') {
          const snapshot = log.slice();
          if (url.searchParams.get('clear') === '1') log.length = 0;
          return json(res, 200, { count: snapshot.length, entries: snapshot });
        }
        if (pathname === '/__control/reset' && req.method === 'POST') {
          log.length = 0;
          delays.clear();
          return json(res, 200, { ok: true });
        }
        return json(res, 404, { error: '未知控制接口' });
      } catch (err) {
        return json(res, 400, { error: String(err && err.message || err) });
      }
    }

    let filePath = safeResolve(siteRoot, pathname);
    const started = Date.now();
    if (!filePath) {
      logRequest({ at: new Date().toISOString(), method: req.method, path: pathname, status: 400, bytes: 0, ms: 0 });
      res.writeHead(400, { 'content-type': 'text/plain; charset=utf-8' });
      res.end('bad path\n');
      return;
    }

    let stat;
    try {
      stat = await fsp.stat(filePath);
      if (stat.isDirectory()) {
        filePath = path.join(filePath, 'index.html');
        stat = await fsp.stat(filePath);
      }
    } catch (e) {
      logRequest({ at: new Date().toISOString(), method: req.method, path: pathname, status: 404, bytes: 0, ms: Date.now() - started });
      res.writeHead(404, { 'content-type': 'text/plain; charset=utf-8', 'cache-control': 'no-store' });
      res.end('not found\n');
      return;
    }

    if (req.method !== 'GET' && req.method !== 'HEAD') {
      logRequest({ at: new Date().toISOString(), method: req.method, path: pathname, status: 405, bytes: 0, ms: 0 });
      res.writeHead(405, { allow: 'GET, HEAD', 'content-type': 'text/plain; charset=utf-8' });
      res.end('method not allowed\n');
      return;
    }

    const ms = delayFor(pathname);
    if (ms > 0) {
      await new Promise((resolve) => {
        const timer = setTimeout(resolve, ms);
        req.on('close', () => { clearTimeout(timer); resolve(); });
      });
      if (res.destroyed || res.writableEnded) {
        logRequest({ at: new Date().toISOString(), method: req.method, path: pathname, status: 499, bytes: 0, ms: Date.now() - started, delayed: ms });
        return;
      }
    }

    const ext = path.extname(filePath).toLowerCase();
    const headers = {
      'content-type': MIME[ext] || 'application/octet-stream',
      'content-length': String(stat.size),
      'cache-control': 'no-store',
      'x-content-type-options': 'nosniff',
    };
    res.writeHead(200, headers);
    if (req.method === 'HEAD') {
      res.end();
      logRequest({ at: new Date().toISOString(), method: req.method, path: pathname, status: 200, bytes: 0, ms: Date.now() - started, delayed: ms });
      return;
    }
    const stream = fs.createReadStream(filePath);
    stream.on('error', () => { try { res.destroy(); } catch (e) { /* ignore */ } });
    stream.pipe(res);
    res.on('finish', () => {
      logRequest({
        at: new Date().toISOString(),
        method: req.method,
        path: pathname,
        status: res.statusCode,
        bytes: stat.size,
        ms: Date.now() - started,
        delayed: ms,
      });
    });
  });

  server.on('connection', (socket) => {
    sockets.add(socket);
    socket.on('close', () => sockets.delete(socket));
  });

  return {
    server,
    log,
    delays,
    listen(port = 0, host = '127.0.0.1') {
      return new Promise((resolve, reject) => {
        server.once('error', reject);
        server.listen(port, host, () => {
          server.off('error', reject);
          resolve(server.address());
        });
      });
    },
    close() {
      for (const s of sockets) s.destroy();
      return new Promise((resolve) => server.close(resolve));
    },
  };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const args = parseArgs(process.argv.slice(2));
  const app = createServer({ site: args.site });
  const addr = await app.listen(args.port, '127.0.0.1');
  console.log(`拼版夹演示服务：http://${addr.address}:${addr.port}/`);
  console.log(`静态目录：${args.site}`);
  console.log('按 Ctrl+C 停止。');
  process.on('SIGINT', async () => {
    await app.close();
    process.exit(0);
  });
}
