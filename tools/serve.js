/**
 * 零依赖本地静态服务器（仅监听 127.0.0.1，合成输入）。
 *
 * 用法：
 *   node tools/serve.js            # 默认 http://127.0.0.1:8123/
 *   PORT=8200 node tools/serve.js
 *   node tools/serve.js --port 0   # 随机端口（测试用，启动行打印实际端口）
 *
 * 特性：
 *   - 正确的 ES Module MIME（text/javascript）；
 *   - /tiles/*.bin 发送 Cache-Control: no-store，保证核验计数来自真实请求；
 *   - GET /__server-stats 返回服务端视角的块请求/字节计数（供浏览器端到端测试核对）；
 *   - 启动时幂等生成合成块文件。
 */

import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { generateTiles, DEFAULT_ROOT } from './generate-tiles.js';
import { makeTileBytes } from '../src/core/tiles.js';

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.bin': 'application/octet-stream',
  '.txt': 'text/plain; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
};

export function createServerStats() {
  return {
    startedAt: new Date().toISOString(),
    totalRequests: 0,
    tileRequests: 0,
    tileBytes: 0,
    tileStatuses: {},
    log: [],
  };
}

/** 块文件名约定：/tiles/x<x>_y<y>_v<version>.bin（坐标可为负）。 */
const TILE_URL_RE = /^\/tiles\/x(-?\d+)_y(-?\d+)_v(\d+)\.bin$/;

function recordTileServed(stats, pathname, bytes) {
  stats.tileRequests += 1;
  stats.tileBytes += bytes;
  stats.tileStatuses['200'] = (stats.tileStatuses['200'] || 0) + 1;
  if (stats.log.length < 500) {
    stats.log.push({ method: 'GET', path: pathname, bytes, at: Date.now(), source: 'synthesized' });
  }
}

/** 磁盘上没有预生成块文件时，按同一标准编码实时合成 64 字节（仍是合成输入）。 */
function serveSyntheticTile(req, res, stats, pathname) {
  const m = TILE_URL_RE.exec(pathname);
  if (!m) return false;
  try {
    const x = Number(m[1]);
    const y = Number(m[2]);
    const version = Number(m[3]);
    const bytes = makeTileBytes(x, y, version);
    res.writeHead(200, {
      'Content-Type': 'application/octet-stream',
      'Content-Length': bytes.byteLength,
      'Cache-Control': 'no-store',
      'X-Tile-Source': 'synthesized',
    });
    res.end(Buffer.from(bytes));
    recordTileServed(stats, pathname, bytes.byteLength);
    return true;
  } catch (err) {
    const body = JSON.stringify({ error: 'bad tile coordinate/version', detail: String(err.message || err) });
    res.writeHead(400, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
    res.end(body);
    return true;
  }
}

/**
 * 创建静态请求处理器。
 * @param {string} rootDir 站点根目录
 * @param {ReturnType<createServerStats>} [stats]
 */
export function createStaticHandler(rootDir, stats = createServerStats()) {
  const root = path.resolve(rootDir);

  function sendJson(res, statusCode, payload) {
    const body = JSON.stringify(payload);
    res.writeHead(statusCode, {
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'no-store',
    });
    res.end(body);
  }

  return function handler(req, res) {
    stats.totalRequests += 1;
    const url = new URL(req.url, `http://${req.headers.host || '127.0.0.1'}`);
    const pathname = decodeURIComponent(url.pathname);

    if (pathname === '/__server-stats') {
      sendJson(res, 200, stats);
      return;
    }
    if (pathname === '/healthz') {
      sendJson(res, 200, { ok: true });
      return;
    }

    // 防路径穿越：规范化后必须仍在 root 内。
    const relPath = pathname === '/' ? '/index.html' : pathname;
    const absPath = path.normalize(path.join(root, relPath));
    if (absPath !== root && !absPath.startsWith(root + path.sep)) {
      sendJson(res, 403, { error: 'forbidden' });
      return;
    }

    fs.stat(absPath, (err, fileStat) => {
      if (err || !fileStat.isFile()) {
        // 块文件可能尚未由 generate-tiles 物化：按命名约定实时合成标准 64 字节。
        if (TILE_URL_RE.test(pathname) && serveSyntheticTile(req, res, stats, pathname)) {
          return;
        }
        sendJson(res, 404, { error: 'not found', path: pathname });
        return;
      }

      const ext = path.extname(absPath).toLowerCase();
      const isTile = absPath.startsWith(path.join(root, 'tiles') + path.sep) && ext === '.bin';
      const headers = {
        'Content-Type': MIME[ext] || 'application/octet-stream',
        'Content-Length': fileStat.size,
      };
      if (isTile) {
        // 块内容始终以图源实时口径为准，禁止浏览器启发式缓存掩盖取数。
        headers['Cache-Control'] = 'no-store';
        headers['X-Tile-Source'] = 'file';
      } else {
        headers['Cache-Control'] = 'no-cache';
      }

      res.writeHead(200, headers);
      const stream = fs.createReadStream(absPath);
      stream.on('error', () => {
        if (!res.headersSent) res.writeHead(500);
        res.end();
      });
      stream.pipe(res);

      if (isTile) {
        stats.tileRequests += 1;
        stats.tileBytes += fileStat.size;
        stats.tileStatuses['200'] = (stats.tileStatuses['200'] || 0) + 1;
        if (stats.log.length < 500) {
          stats.log.push({ method: req.method, path: pathname, bytes: fileStat.size, at: Date.now(), source: 'file' });
        }
      }
    });
  };
}

export function createStaticServer(rootDir = DEFAULT_ROOT, stats = createServerStats()) {
  return http.createServer(createStaticHandler(rootDir, stats));
}

/** 启动服务器；port=0 时由系统分配端口，返回实际端口。 */
export async function startServer({ rootDir = DEFAULT_ROOT, port = 8123, generate = true } = {}) {
  if (generate) generateTiles({ rootDir, verbose: false });
  const stats = createServerStats();
  const server = createStaticServer(rootDir, stats);
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(port, '127.0.0.1', resolve);
  });
  const address = server.address();
  return {
    server,
    stats,
    port: address.port,
    url: `http://127.0.0.1:${address.port}`,
    close: () => new Promise((resolve) => server.close(resolve)),
  };
}

function parsePortArg() {
  const arg = process.argv.slice(2).find((a) => a.startsWith('--port='));
  if (arg) return Number(arg.split('=')[1]);
  const idx = process.argv.indexOf('--port');
  if (idx >= 0 && process.argv[idx + 1]) return Number(process.argv[idx + 1]);
  return Number(process.env.PORT) || 8123;
}

function isMain() {
  const entry = process.argv[1] ? path.resolve(process.argv[1]) : '';
  return entry === fileURLToPath(import.meta.url);
}

if (isMain()) {
  const port = parsePortArg();
  startServer({ port })
    .then(({ url }) => {
      console.log(`SERVER_READY ${url}/`);
      console.log('浏览器入口：index.html；自动化测试页：browser-tests.html');
      console.log('按 Ctrl+C 停止服务。');
    })
    .catch((err) => {
      console.error('服务器启动失败：', err);
      process.exit(1);
    });
}
