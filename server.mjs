import http from 'node:http';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PUBLIC_DIR = path.join(__dirname, 'public');

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
};

function sendJson(res, code, obj) {
  res.writeHead(code, { 'Content-Type': 'application/json; charset=utf-8' });
  res.end(JSON.stringify(obj));
}

/**
 * 本地模拟远端：
 *  - GET /api/suggest?q=...[&delay=ms]  随机 20~250ms 延迟返回合成候选（可用 delay 强制，模拟乱序）
 *  - GET /api/stats                     远端实际收到的查询次数与日志
 *  - GET|POST /api/reset                清零统计
 *  - 其余路径作为 public/ 下的静态文件服务
 */
export function createServer() {
  const stats = { count: 0, log: [] };
  let seq = 0;

  const server = http.createServer((req, res) => {
    const url = new URL(req.url, 'http://localhost');

    if (url.pathname === '/api/suggest') {
      const q = url.searchParams.get('q') ?? '';
      const delayParam = url.searchParams.get('delay');
      const delay =
        delayParam !== null
          ? Math.min(Math.max(parseInt(delayParam, 10) || 0, 0), 2000)
          : 20 + Math.floor(Math.random() * 230);
      const mySeq = ++seq;
      stats.count++;
      stats.log.push({ seq: mySeq, query: q, at: Date.now() });
      setTimeout(() => {
        const suggestions =
          q === '' ? [] : Array.from({ length: 5 }, (_, i) => `${q} · 候选 ${i + 1}`);
        sendJson(res, 200, { query: q, seq: mySeq, delay, suggestions });
      }, delay);
      return;
    }

    if (url.pathname === '/api/stats') {
      sendJson(res, 200, { count: stats.count, log: stats.log.slice(-50) });
      return;
    }

    if (url.pathname === '/api/reset') {
      stats.count = 0;
      stats.log.length = 0;
      sendJson(res, 200, { ok: true });
      return;
    }

    // 静态文件
    const rel = url.pathname === '/' ? '/index.html' : url.pathname;
    const filePath = path.join(PUBLIC_DIR, path.normalize(rel));
    if (filePath !== PUBLIC_DIR && !filePath.startsWith(PUBLIC_DIR + path.sep)) {
      sendJson(res, 403, { error: 'forbidden' });
      return;
    }
    readFile(filePath).then(
      (buf) => {
        res.writeHead(200, {
          'Content-Type': MIME[path.extname(filePath)] || 'application/octet-stream',
        });
        res.end(buf);
      },
      () => sendJson(res, 404, { error: 'not found' })
    );
  });

  return server;
}

const isMain =
  process.argv[1] && fileURLToPath(import.meta.url) === path.resolve(process.argv[1]);
if (isMain) {
  const port = Number(process.env.PORT) || 8123;
  createServer().listen(port, () => {
    console.log(`演示入口:   http://localhost:${port}/`);
    console.log(`浏览器测试: http://localhost:${port}/test.html`);
  });
}
