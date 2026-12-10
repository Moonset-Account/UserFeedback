// 本地 HTTP 服务：纯 Node 内置模块，零依赖、零外网访问。
//   GET /                       浏览器入口页面
//   GET /ndjson-parser.js 等    静态资源（仅限 public 目录内）
//   GET /api/stream?scenario=   按场景分块下发合成 NDJSON；sample 场景会暂停
//   GET /api/resume?token=      恢复被暂停的 sample 连接
import http from 'node:http';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import crypto from 'node:crypto';
import { buildScenario, SCENARIOS } from './scenarios.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PUBLIC_DIR = path.resolve(__dirname, '..', 'public');
const PORT = Number(process.env.PORT) || 8123;

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
};

// token -> { resume(), close() }，暂停中的连接
const paused = new Map();

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function serveStatic(req, res) {
  const url = new URL(req.url, `http://${req.headers.host}`);
  let pathname = decodeURIComponent(url.pathname);
  if (pathname === '/') pathname = '/index.html';
  const filePath = path.join(PUBLIC_DIR, pathname);
  // 防目录穿越：解析后的路径必须仍在 PUBLIC_DIR 内
  if (!filePath.startsWith(PUBLIC_DIR + path.sep) && filePath !== PUBLIC_DIR) {
    res.writeHead(403).end('Forbidden');
    return;
  }
  try {
    const data = await readFile(filePath);
    res.writeHead(200, { 'Content-Type': MIME[path.extname(filePath)] || 'application/octet-stream' });
    res.end(data);
  } catch {
    res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' }).end('Not Found');
  }
}

function writeChunk(res, bytes) {
  // res.write 对带 byteOffset 的 Uint8Array 视图支持不一致，
  // 统一拷贝成偏移为 0 的紧凑 Buffer，保证线上字节与视图逻辑字节完全一致。
  const compact = Buffer.from(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  return new Promise((resolve, reject) => {
    res.write(compact, (err) => (err ? reject(err) : resolve()));
  });
}

async function handleStream(req, res) {
  const url = new URL(req.url, `http://${req.headers.host}`);
  const name = url.searchParams.get('scenario') || 'sample';
  const scenario = buildScenario(name);
  if (!scenario) {
    res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
    res.end(JSON.stringify({ error: `unknown scenario: ${name}` }));
    return;
  }

  // 暂停场景需要在响应头发出前就生成 token（writeHead 之后不能再 setHeader）
  const token = scenario.pauseAfterInitial ? crypto.randomBytes(8).toString('hex') : null;
  const headers = {
    'Content-Type': 'application/x-ndjson; charset=utf-8',
    'Cache-Control': 'no-store',
  };
  if (token) headers['X-Resume-Token'] = token;
  res.writeHead(200, headers);

  let closed = false;
  req.on('close', () => { closed = true; });

  try {
    for (const chunk of scenario.initialChunks) {
      if (closed) return;
      await writeChunk(res, chunk);
    }

    if (scenario.pauseAfterInitial) {
      // 暂停：不结束响应，等待 /api/resume?token=... 恢复。
      // token 已随初始响应头 X-Resume-Token 发给浏览器。
      // 先写一个 0 字节块 flush，确保初始数据与响应头立即分发。
      await new Promise((resolve) => res.write(new Uint8Array(0), resolve));

      await new Promise((resolve) => {
        const timer = setTimeout(() => {
          paused.delete(token);
          resolve(); // 30 秒兜底自动恢复，避免连接永久挂起
        }, 30_000);
        paused.set(token, {
          resume: () => { clearTimeout(timer); paused.delete(token); resolve(); },
          close: () => { clearTimeout(timer); paused.delete(token); resolve(); },
        });
      });
      if (closed) return;
    }

    for (const part of scenario.tailChunks) {
      if (closed) return;
      if (part.delayMs) await sleep(part.delayMs);
      await writeChunk(res, part.bytes);
    }

    if (!closed) res.end();
  } catch (err) {
    if (!closed) {
      res.writeHead(500);
      res.end(String(err));
    }
  }
}

async function handleResume(req, res) {
  const url = new URL(req.url, `http://${req.headers.host}`);
  const token = url.searchParams.get('token') || '';
  const entry = paused.get(token);
  if (!entry) {
    res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
    res.end(JSON.stringify({ ok: false, error: 'unknown or expired token' }));
    return;
  }
  entry.resume();
  res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
  res.end(JSON.stringify({ ok: true }));
}

const server = http.createServer((req, res) => {
  const url = new URL(req.url, `http://${req.headers.host}`);
  if (url.pathname === '/api/stream') return handleStream(req, res);
  if (url.pathname === '/api/resume') return handleResume(req, res);
  if (url.pathname === '/api/scenarios') {
    res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
    res.end(JSON.stringify(Object.keys(SCENARIOS)));
    return;
  }
  return serveStatic(req, res);
});

// 仅在作为主模块直接运行时监听端口；被测试文件 import 时不自动启动
if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  server.listen(PORT, () => {
    console.log(`本地服务已启动: http://localhost:${PORT}/`);
    console.log('仅监听 localhost，合成数据，不访问任何外部目标。');
  });
}

export { server };
