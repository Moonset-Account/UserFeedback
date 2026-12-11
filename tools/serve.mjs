#!/usr/bin/env node
// 零依赖本地静态服务器：服务工作区根目录，输出 JSONL 访问日志。
// 用法：node tools/serve.mjs [--port 8123] [--host 127.0.0.1] [--log logs/access.jsonl]
// 也可使用 python3 -m http.server 8123（本项目推荐用本服务器以获得正确 MIME 与日志）。

import http from 'node:http';
import { stat } from 'node:fs/promises';
import { createReadStream } from 'node:fs';
import { appendFile, mkdir } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
export const ROOT = path.resolve(__dirname, '..');

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.vtt': 'text/vtt; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.ico': 'image/x-icon',
  '.md': 'text/markdown; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8'
};

export function parseArgs(argv = process.argv.slice(2)) {
  const args = { port: Number(process.env.PORT ?? 8123), host: process.env.HOST ?? '127.0.0.1', log: path.join(ROOT, 'logs', 'access.jsonl') };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    const next = () => argv[++i];
    if (arg === '--port' || arg.startsWith('--port=')) {
      args.port = Number(arg.startsWith('--port=') ? arg.slice('--port='.length) : next());
    } else if (arg === '--host' || arg.startsWith('--host=')) {
      args.host = arg.startsWith('--host=') ? arg.slice('--host='.length) : next();
    } else if (arg === '--log' || arg.startsWith('--log=')) {
      args.log = arg.startsWith('--log=') ? arg.slice('--log='.length) : next();
    } else if (arg === '--root' || arg.startsWith('--root=')) {
      args.root = arg.startsWith('--root=') ? arg.slice('--root='.length) : next();
    }
  }
  args.root = path.resolve(args.root ?? ROOT);
  args.log = path.resolve(args.log);
  return args;
}

export function createServer(options = {}) {
  const root = path.resolve(options.root ?? ROOT);
  const logFile = options.logFile ?? path.join(ROOT, 'logs', 'access.jsonl');

  const writeLog = async (record) => {
    try {
      await mkdir(path.dirname(logFile), { recursive: true });
      await appendFile(logFile, `${JSON.stringify(record)}\n`, 'utf8');
    } catch {
      // 日志失败不应影响静态服务
    }
  };

  const server = http.createServer(async (req, res) => {
    const started = Date.now();
    const record = {
      ts: new Date().toISOString(),
      method: req.method,
      path: null,
      status: 0,
      bytes: 0,
      durationMs: 0,
      ua: req.headers['user-agent'] ?? ''
    };
    const finish = (status, bytes = 0) => {
      record.status = status;
      record.bytes = bytes;
      record.durationMs = Date.now() - started;
      res.on('finish', () => {
        writeLog(record);
        const flag = record.path.includes('/internal/') ? ' [INTERNAL]' : '';
        console.log(`${record.ts} ${record.method} ${record.path} -> ${status} ${bytes}B ${record.durationMs}ms${flag}`);
      });
    };

    try {
      const url = new URL(req.url, 'http://localhost');
      let pathname = decodeURIComponent(url.pathname);
      record.path = pathname;
      if (req.method !== 'GET' && req.method !== 'HEAD') {
        res.writeHead(405, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('Method Not Allowed');
        finish(405);
        return;
      }
      if (pathname === '/') pathname = '/index.html';

      const resolved = path.normalize(path.join(root, pathname));
      if (!resolved.startsWith(root + path.sep) && resolved !== root) {
        res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('Forbidden');
        finish(403);
        return;
      }

      let fileStat;
      try {
        fileStat = await stat(resolved);
      } catch {
        res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
        res.end(JSON.stringify({ error: 'not found', path: pathname }));
        finish(404);
        return;
      }
      if (fileStat.isDirectory()) {
        const index = path.join(resolved, 'index.html');
        fileStat = await stat(index);
        serveFile(index, fileStat);
        return;
      }
      serveFile(resolved, fileStat);

      function serveFile(filePath, statInfo) {
        const ext = path.extname(filePath).toLowerCase();
        res.writeHead(200, {
          'Content-Type': MIME[ext] ?? 'application/octet-stream',
          'Content-Length': statInfo.size,
          'Cache-Control': 'no-cache',
          'X-Content-Type-Options': 'nosniff'
        });
        if (req.method === 'HEAD') {
          res.end();
          finish(200, statInfo.size);
          return;
        }
        const stream = createReadStream(filePath);
        stream.on('error', () => {
          if (!res.headersSent) res.writeHead(500);
          res.end('read error');
          finish(500);
        });
        stream.pipe(res);
        res.on('close', () => {
          if (!res.writableEnded) stream.destroy();
        });
        finish(200, statInfo.size);
      }
    } catch (error) {
      record.path = req.url;
      res.writeHead(400, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end(`Bad Request: ${error.message}`);
      finish(400);
    }
  });

  return server;
}

export function startServer(options = {}) {
  const server = createServer(options);
  const host = options.host ?? '127.0.0.1';
  const port = options.port ?? 8123;
  return new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(port, host, () => resolve(server));
  });
}

async function main() {
  const args = parseArgs();
  const server = await startServer(args);
  const address = server.address();
  const url = `http://${args.host === '0.0.0.0' ? 'localhost' : args.host}:${address.port}/index.html`;
  console.log('');
  console.log('  雨夜信号 · 试映页本地静态服务已启动');
  console.log(`  入口:       ${url}`);
  console.log(`  浏览器自测: http://${args.host === '0.0.0.0' ? 'localhost' : args.host}:${address.port}/tests/browser-tests.html?autorun=1`);
  console.log(`  竞态自动演示: ${url}?race=1`);
  console.log(`  访问日志:   ${args.log}`);
  console.log('  按 Ctrl+C 停止');
  console.log('');
  const shutdown = () => {
    console.log('\n正在停止静态服务…');
    server.close(() => process.exit(0));
    setTimeout(() => process.exit(0), 1000).unref();
  };
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
}

if (process.argv[1] && path.resolve(process.argv[1]) === __filename) {
  main().catch((error) => {
    console.error('静态服务启动失败：', error);
    process.exit(1);
  });
}
