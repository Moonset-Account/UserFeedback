/**
 * local-server.mjs —— 本题专用的本地核验服务器（Node 内置 http，零第三方依赖）。
 *
 * 一个同源 Origin 内扮演题面中的两个服务端（两条逻辑服务线，回执分文件留存）：
 *   1) region-gateway（发送/地域入口，第一跳）：
 *        GET /region/enter?<lang/slide 有序序列>
 *        -> 仅做白名单投影并留回执 R1，随后 302 到 /web/landing.html?<同一规范查询>
 *        （Location 不含片段；浏览器按标准行为继承请求 URL 的 #page=N）
 *   2) deck-download（下载/投影片内容，第二跳）：
 *        GET /api/deck?<同一规范查询>
 *        -> 留回执 R2，返回按“最后非空 lang”解析的合成投影片 JSON
 *
 * 防御性数据最小化：
 *   - 回执只保存【投影后】的规范查询与有序键值对，以及被剔除键的【键名】；
 *     绝不保存 speaker/from 等私有值；
 *   - 访问日志只记录 pathname，不记录 query（当前页地址里的私有查询不会落盘）；
 *   - 所有响应带 Referrer-Policy: no-referrer，浏览器不会把含私有字段的
 *     来源地址放进 Referer；
 *   - 仅绑定 127.0.0.1，不访问任何外部主机。
 */

import http from 'node:http';
import { promises as fs } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  ALLOWED_KEYS,
  parseOrderedPairs,
  projectAllowed,
  canonicalAllowedQuery,
  resolveEffectiveLang,
  resolveEffectiveSlide,
} from '../shared/share-core.mjs';
import { deckForLang } from '../shared/fixtures.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
export const WORKSPACE_ROOT = path.resolve(__dirname, '..');
const WEB_DIR = path.join(WORKSPACE_ROOT, 'web');
const SHARED_DIR = path.join(WORKSPACE_ROOT, 'shared');
const DEFAULT_LOGS_DIR = path.join(WORKSPACE_ROOT, 'logs');

const MIME = Object.freeze({
  '.html': 'text/html; charset=utf-8',
  '.htm': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.ico': 'image/x-icon',
  '.txt': 'text/plain; charset=utf-8',
});

const SECURITY_HEADERS = Object.freeze({
  'Referrer-Policy': 'no-referrer',
  'X-Content-Type-Options': 'nosniff',
  'X-Frame-Options': 'DENY',
  'Content-Security-Policy':
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
  'Cache-Control': 'no-store',
});

function nowIso() {
  return new Date().toISOString();
}

/** 回执/访问日志存储：内存 + JSONL 追加；reset 同时清空并截断文件。 */
function createReceiptStore(logsDir) {
  const regionFile = path.join(logsDir, 'receipts-region.jsonl');
  const deckFile = path.join(logsDir, 'receipts-deck.jsonl');
  const accessFile = path.join(logsDir, 'access.jsonl');

  const store = {
    logsDir,
    region: [],
    deck: [],
    async ensureDir() {
      await fs.mkdir(logsDir, { recursive: true });
    },
    async appendJsonl(file, record) {
      await fs.appendFile(file, `${JSON.stringify(record)}\n`, 'utf8');
    },
    async recordRegion(receipt) {
      this.region.push(receipt);
      await this.ensureDir();
      await this.appendJsonl(regionFile, receipt);
      return receipt;
    },
    async recordDeck(receipt) {
      this.deck.push(receipt);
      await this.ensureDir();
      await this.appendJsonl(deckFile, receipt);
      return receipt;
    },
    async recordAccess(entry) {
      await this.ensureDir();
      await this.appendJsonl(accessFile, entry);
    },
    async reset() {
      this.region = [];
      this.deck = [];
      await this.ensureDir();
      await Promise.all([
        fs.writeFile(regionFile, '', 'utf8').catch(() => {}),
        fs.writeFile(deckFile, '', 'utf8').catch(() => {}),
        fs.writeFile(accessFile, '', 'utf8').catch(() => {}),
      ]);
    },
    allReceipts() {
      return [...this.region, ...this.deck].sort((a, b) => (a.ts < b.ts ? -1 : 1));
    },
  };
  return store;
}

/** 从原始查询计算“最小化回执视图”；droppedKeys 只记录键名，不记录值。 */
function minimizeForReceipt(rawSearch) {
  const rawPairs = parseOrderedPairs(rawSearch);
  const kept = projectAllowed(rawSearch);
  const keptKeySet = new Set(kept.map((p) => p.key));
  const droppedKeys = [];
  for (const p of rawPairs) {
    if (!keptKeySet.has(p.key) && !droppedKeys.includes(p.key)) droppedKeys.push(p.key);
  }
  return {
    query: serializeKept(kept),
    pairs: kept,
    droppedKeys,
  };
}

function serializeKept(pairs) {
  return pairs.map((p) => `${encodeURIComponent(p.key)}=${encodeURIComponent(p.value)}`).join('&');
}

function sendJson(res, status, body) {
  const payload = JSON.stringify(body);
  res.writeHead(status, { ...SECURITY_HEADERS, 'Content-Type': 'application/json; charset=utf-8' });
  res.end(payload);
}

function sendText(res, status, text, contentType = 'text/plain; charset=utf-8') {
  res.writeHead(status, { ...SECURITY_HEADERS, 'Content-Type': contentType });
  res.end(text);
}

/** 防目录穿越：解析后的绝对路径必须仍在 root 之内。 */
function resolveStaticPath(root, pathname) {
  const decoded = decodeURIComponent(pathname);
  const joined = path.normalize(path.join(root, decoded));
  if (joined !== root && !joined.startsWith(root + path.sep)) return null;
  return joined;
}

async function serveStatic(req, res, pathname) {
  let root = WEB_DIR;
  let rel = pathname;
  if (pathname.startsWith('/shared/')) {
    root = SHARED_DIR;
    rel = pathname.slice('/shared'.length); // 保留 leading '/'
  } else if (pathname === '/shared') {
    res.writeHead(302, { ...SECURITY_HEADERS, Location: '/shared/' });
    res.end();
    return;
  } else if (pathname.startsWith('/web/')) {
    rel = pathname.slice('/web'.length);
  } else if (pathname === '/web') {
    res.writeHead(302, { ...SECURITY_HEADERS, Location: '/web/' });
    res.end();
    return;
  }

  let filePath = resolveStaticPath(root, rel);
  if (!filePath) {
    sendText(res, 403, '403 Forbidden');
    return;
  }
  const stat = await fs.stat(filePath).catch(() => null);
  if (stat && stat.isDirectory()) filePath = path.join(filePath, 'index.html');

  const data = await fs.readFile(filePath).catch(() => null);
  if (data === null) {
    sendText(res, 404, '404 Not Found: 本地合成样例中不存在该文件');
    return;
  }
  const ext = path.extname(filePath).toLowerCase();
  res.writeHead(200, {
    ...SECURITY_HEADERS,
    'Content-Type': MIME[ext] ?? 'application/octet-stream',
    'Content-Length': data.length,
  });
  res.end(data);
}

/**
 * 创建 HTTP 应用（不监听端口），便于测试与 E2E 复用。
 * @returns {{ server: http.Server, store: ReturnType<typeof createReceiptStore> }}
 */
export function createApp(options = {}) {
  const logsDir = options.logsDir ?? DEFAULT_LOGS_DIR;
  const quiet = Boolean(options.quiet);
  const log = (...args) => { if (!quiet) console.log(...args); };
  const store = createReceiptStore(logsDir);
  let receiptSeq = 0;

  const server = http.createServer(async (req, res) => {
    const started = Date.now();
    const url = new URL(req.url, 'http://127.0.0.1');
    const pathname = url.pathname;
    const rawSearch = url.search; // 含前导 '?'；我们只在内存中瞬时使用

    try {
      // ---- 核验辅助端点（仅本地测试使用） ----
      if (req.method === 'GET' && pathname === '/__health') {
        sendJson(res, 200, { ok: true, service: 'feishu-share-local-verification', ts: nowIso() });
        return;
      }

      if (req.method === 'GET' && pathname === '/__receipts') {
        sendJson(res, 200, {
          region: store.region,
          deck: store.deck,
          all: store.allReceipts(),
          allowedKeys: [...ALLOWED_KEYS],
        });
        return;
      }

      if (req.method === 'POST' && pathname === '/__reset') {
        await store.reset();
        sendJson(res, 200, { reset: true, ts: nowIso() });
        return;
      }

      // 避免浏览器自动请求 favicon 产生 404 噪音（本核验台不提供图标）。
      if (req.method === 'GET' && pathname === '/favicon.ico') {
        res.writeHead(204, SECURITY_HEADERS);
        res.end();
        return;
      }

      if (req.method === 'GET' && pathname === '/__privacy-scan') {
        // 方便人工核验：直接汇总当前回执内存中的私有标记命中（标记来自合成 fixtures）。
        const { secretMarkers } = await import('../shared/fixtures.mjs');
        const blob = JSON.stringify(store.allReceipts());
        const counts = {};
        let total = 0;
        for (const m of secretMarkers()) {
          let n = 0;
          let i = blob.indexOf(m);
          while (i !== -1) { n += 1; i = blob.indexOf(m, i + m.length); }
          counts[m] = n;
          total += n;
        }
        sendJson(res, 200, { totalHits: total, counts });
        return;
      }

      // ---- 第一跳：同源地域入口（发送） ----
      if (req.method === 'GET' && pathname === '/region/enter') {
        const minimized = minimizeForReceipt(rawSearch);
        receiptSeq += 1;
        const location = `/web/landing.html${minimized.query ? `?${minimized.query}` : ''}`;
        const receipt = {
          id: `R1-${String(receiptSeq).padStart(4, '0')}`,
          hop: 1,
          service: 'region-gateway',
          phase: 'send',
          kind: 'region-redirect',
          ts: nowIso(),
          method: 'GET',
          path: pathname,
          query: minimized.query,
          pairs: minimized.pairs,
          droppedKeys: minimized.droppedKeys,
          status: 302,
          location,
          elapsedMs: Date.now() - started,
        };
        await store.recordRegion(receipt);
        res.writeHead(302, { ...SECURITY_HEADERS, Location: location });
        res.end();
        log(
          `[hop1 region] 302 ${location}${minimized.droppedKeys.length ? `  droppedKeys=${minimized.droppedKeys.join(',')}(names only)` : ''}`,
        );
        await store.recordAccess({ ts: receipt.ts, method: 'GET', pathname, status: 302 });
        return;
      }

      // ---- 第二跳：投影片内容下载 ----
      if (req.method === 'GET' && pathname === '/api/deck') {
        const minimized = minimizeForReceipt(rawSearch);
        const effectiveLang = resolveEffectiveLang(rawSearch);
        const effectiveSlide = resolveEffectiveSlide(rawSearch);
        const deck = deckForLang(effectiveLang);
        const body = JSON.stringify({
          ...deck,
          requestedQuery: minimized.query,
          effectiveLang,
          effectiveSlide,
        });
        receiptSeq += 1;
        const receipt = {
          id: `R2-${String(receiptSeq).padStart(4, '0')}`,
          hop: 2,
          service: 'deck-download',
          phase: 'download',
          kind: 'deck-content',
          ts: nowIso(),
          method: 'GET',
          path: pathname,
          query: minimized.query,
          pairs: minimized.pairs,
          droppedKeys: minimized.droppedKeys,
          status: 200,
          effectiveLang,
          effectiveSlide,
          bytes: Buffer.byteLength(body),
          elapsedMs: Date.now() - started,
        };
        await store.recordDeck(receipt);
        res.writeHead(200, {
          ...SECURITY_HEADERS,
          'Content-Type': 'application/json; charset=utf-8',
          'Content-Length': Buffer.byteLength(body),
        });
        res.end(body);
        log(`[hop2 deck] 200 lang=${effectiveLang} slide=${effectiveSlide} q="${minimized.query}"`);
        await store.recordAccess({ ts: receipt.ts, method: 'GET', pathname, status: 200 });
        return;
      }

      if (req.method === 'GET' || req.method === 'HEAD') {
        await serveStatic(req, res, pathname);
        await store.recordAccess({
          ts: nowIso(),
          method: req.method,
          pathname, // 刻意不记录 url.search
          status: res.statusCode,
        });
        return;
      }

      sendJson(res, 405, { error: 'Method Not Allowed' });
    } catch (err) {
      console.error('[server] handler error:', err);
      if (!res.headersSent) sendJson(res, 500, { error: 'internal error' });
      else res.end();
    }
  });

  return { server, store };
}

/** 启动服务并返回基址与关闭函数；测试/E2E 使用 port=0 获取临时端口。 */
export async function startServer(options = {}) {
  const port = options.port ?? Number(process.env.PORT || 8123);
  const host = options.host ?? '127.0.0.1';
  const { server, store } = createApp({ logsDir: options.logsDir, quiet: options.quiet });
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(port, host, resolve);
  });
  const address = server.address();
  const actualPort = typeof address === 'object' && address ? address.port : port;
  const baseUrl = `http://${host}:${actualPort}`;
  return {
    server,
    store,
    port: actualPort,
    baseUrl,
    close: () => new Promise((resolve) => server.close(() => resolve())),
  };
}

// 直接运行时启动；被测试 import 时不自动监听。
if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const preferred = Number(process.env.PORT || 8123);
  startServer({ port: preferred }).then(({ baseUrl }) => {
    console.log('');
    console.log('  飞书投影片分享 · 本地核验服务器（零依赖 / 仅合成数据 / 仅 localhost）');
    console.log(`  浏览器入口:        ${baseUrl}/`);
    console.log(`  冷开法语基线:      ${baseUrl}/web/viewer.html?lang=fr&slide=1#page=1`);
    console.log(`  历史退回复现地址:  ${baseUrl}${'/web/viewer.html?lang=en&lang=fr&slide=2&slide=&slide=6&speaker=...&from=...#page=6'}`);
    console.log(`  两跳回执(JSON):    ${baseUrl}/__receipts`);
    console.log(`  隐私命中扫描:      ${baseUrl}/__privacy-scan`);
    console.log('  停止: Ctrl+C');
    console.log('');
  }).catch((err) => {
    if (err && err.code === 'EADDRINUSE') {
      console.error(`端口 ${preferred} 已被占用：请设置 PORT=其他端口 后重试，或停止占用进程。`);
    } else {
      console.error(err);
    }
    process.exit(1);
  });
}
