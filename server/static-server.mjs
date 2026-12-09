/**
 * 零依赖本地 HTTP 静态服务（Node 内置 http/fs/path）。
 *
 * 作用：
 *  1. 以正确的 JS MIME 下发 public/ 下的校版页与版本化标尺模块；
 *  2. 对 /release/ruler-release.json 提供“可被测试控制的发行指针”：
 *     初始 current=v1（读自 public/release/ruler-release.json），
 *     测试可 POST /__test/release {"version":"v2"} 模拟一次发行替换；
 *  3. 对 /modules/ruler/<version>/ruler.js 的真实到达请求做权威计数（含 200 的 v1
 *     求值失败响应与 v2 成功响应），供核验脚本三方对账
 *     （服务器计数 / Chrome CDP 网络事件 / 页面加载器统计）。
 *
 * 仅绑定 127.0.0.1，只服务本工作区合成文件；不访问网络、不安装依赖。
 */
import http from 'node:http';
import { readFile } from 'node:fs/promises';
import { createReadStream, stat } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, normalize, resolve, extname } from 'node:path';

const __dirname = dirname(fileURLToPath(import.meta.url));
export const DEFAULT_PUBLIC_DIR = resolve(__dirname, '..', 'public');
const MANIFEST_REL = join('release', 'ruler-release.json');
const MODULE_PATH_RE = /^\/modules\/ruler\/(v1|v2)\/ruler\.js$/;

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.ico': 'image/x-icon',
  '.txt': 'text/plain; charset=utf-8',
  '.map': 'application/json; charset=utf-8',
};

function jsonResponse(res, statusCode, body) {
  const payload = JSON.stringify(body, null, 2);
  res.writeHead(statusCode, {
    'content-type': 'application/json; charset=utf-8',
    'cache-control': 'no-store',
  });
  res.end(payload);
}

async function readJsonFile(filePath) {
  const raw = await readFile(filePath, 'utf8');
  return JSON.parse(raw);
}

/**
 * 创建并启动服务器。
 * @param {{ publicDir?: string, port?: number, host?: string, verbose?: boolean }} [options]
 * @returns {Promise<{server: http.Server, port: number, baseUrl: string, state: ServerState, close: () => Promise<void>}>}
 */
export async function startServer(options = {}) {
  const publicDir = resolve(options.publicDir || DEFAULT_PUBLIC_DIR);
  const host = options.host || '127.0.0.1';
  const preferredPort = options.port ?? Number(process.env.PORT ?? 8123);
  const verbose = options.verbose ?? true;

  // 初始发行清单来自磁盘夹具（与纯静态服务看到的文件一致）。
  const initialManifest = await readJsonFile(join(publicDir, MANIFEST_REL));
  if (!initialManifest?.current || !initialManifest.releases?.[initialManifest.current]) {
    throw new Error(`发行清单无效：${join(publicDir, MANIFEST_REL)}`);
  }

  /** @type {ServerState} */
  const state = {
    publicDir,
    manifest: initialManifest,
    currentVersion: initialManifest.current,
    moduleRequests: [],
    startedAt: new Date().toISOString(),
    requestSeq: 0,
  };

  const log = (...args) => {
    if (verbose) console.log(`[static-server] ${new Date().toISOString()}`, ...args);
  };

  function publicState() {
    return {
      host,
      publicDir,
      currentVersion: state.currentVersion,
      releaseVersions: Object.keys(state.manifest.releases),
      moduleRequestCount: state.moduleRequests.length,
      moduleRequests: state.moduleRequests.map((r) => ({ ...r })),
      startedAt: state.startedAt,
    };
  }

  async function readBody(req) {
    return await new Promise((resolveBody, rejectBody) => {
      const chunks = [];
      let size = 0;
      req.on('data', (chunk) => {
        size += chunk.length;
        if (size > 64 * 1024) {
          rejectBody(new Error('请求体过大'));
          req.destroy();
          return;
        }
        chunks.push(chunk);
      });
      req.on('end', () => resolveBody(Buffer.concat(chunks).toString('utf8')));
      req.on('error', rejectBody);
    });
  }

  function serveStatic(req, res, pathname) {
    // 防路径穿越：规范化后必须仍在 publicDir 内。
    const relativePath = decodeURIComponent(pathname.replace(/^\/+/, '')) || 'index.html';
    const filePath = normalize(join(publicDir, relativePath));
    if (!filePath.startsWith(publicDir + requireSeparator())) {
      jsonResponse(res, 403, { error: 'forbidden', path: pathname });
      return;
    }

    stat(filePath, (err, statsInfo) => {
      if (err || !statsInfo.isFile()) {
        // 目录请求回退 index.html（本项目只有单页）。
        if (!extname(filePath)) {
          const indexPath = join(publicDir, 'index.html');
          sendFile(indexPath, req, res, true);
          return;
        }
        jsonResponse(res, 404, { error: 'not found', path: pathname });
        return;
      }
      sendFile(filePath, req, res, false);
    });
  }

  function requireSeparator() {
    return process.platform === 'win32' ? '\\' : '/';
  }

  function sendFile(filePath, req, res, isIndexFallback) {
    const ext = extname(filePath).toLowerCase();
    const contentType = MIME[ext] || 'application/octet-stream';
    // 模块与清单均不做长缓存：验证要求每次打开都能观察发行替换；
    // 加载器自身的会话缓存才是请求次数上限的保证。
    const headers = { 'content-type': contentType, 'cache-control': 'no-store' };
    if (req.method === 'HEAD') {
      res.writeHead(200, headers);
      res.end();
      return;
    }
    const stream = createReadStream(filePath);
    stream.on('error', () => {
      if (!res.headersSent) jsonResponse(res, 500, { error: 'read failed' });
      else res.destroy();
    });
    res.writeHead(200, headers);
    stream.pipe(res);
    if (isIndexFallback) log(`static fallback index for ${req.url}`);
  }

  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url, `http://${host}`);
    const pathname = url.pathname;

    // ---- 测试控制 API（仅本地核验用，命名空间 /__test/） ----
    if (pathname.startsWith('/__test/')) {
      try {
        if (pathname === '/__test/state' && req.method === 'GET') {
          jsonResponse(res, 200, publicState());
          return;
        }
        if (pathname === '/__test/release' && req.method === 'POST') {
          const body = await readBody(req);
          let parsed = {};
          try {
            parsed = body ? JSON.parse(body) : {};
          } catch {
            jsonResponse(res, 400, { error: 'invalid JSON' });
            return;
          }
          const next = parsed.version;
          if (!next || !state.manifest.releases[next]) {
            jsonResponse(res, 400, {
              error: 'unknown release version',
              requested: next ?? null,
              available: Object.keys(state.manifest.releases),
            });
            return;
          }
          const previous = state.currentVersion;
          state.currentVersion = next; // 模拟一次发行替换：指针切换，原页面无需刷新
          log(`RELEASE SWITCH ${previous} -> ${next}`);
          jsonResponse(res, 200, { ok: true, previous, currentVersion: next, state: publicState() });
          return;
        }
        if (pathname === '/__test/reset' && req.method === 'POST') {
          state.moduleRequests.length = 0;
          state.currentVersion = initialManifest.current;
          state.requestSeq = 0;
          log(`RESET release -> ${state.currentVersion}, module request log cleared`);
          jsonResponse(res, 200, { ok: true, state: publicState() });
          return;
        }
        jsonResponse(res, 404, { error: 'unknown test control route', path: pathname });
      } catch (err) {
        jsonResponse(res, 500, { error: String(err && err.message ? err.message : err) });
      }
      return;
    }

    // ---- 动态发行清单：始终返回当前指针（文件夹具提供版本描述） ----
    if (pathname === '/release/ruler-release.json' && req.method === 'GET') {
      const manifest = { ...state.manifest, current: state.currentVersion };
      res.writeHead(200, {
        'content-type': MIME['.json'],
        'cache-control': 'no-store',
      });
      res.end(JSON.stringify(manifest, null, 2));
      return;
    }

    // ---- 模块请求权威计数：请求到达即记录，响应结束补状态/耗时 ----
    const moduleMatch = MODULE_PATH_RE.exec(pathname);
    if (moduleMatch) {
      const version = moduleMatch[1];
      const record = {
        seq: (state.requestSeq += 1),
        version,
        pathname,
        url: req.url,
        method: req.method,
        arrivedAt: new Date().toISOString(),
        statusCode: null,
        durationMs: null,
      };
      state.moduleRequests.push(record);
      const started = performance.now();
      res.on('finish', () => {
        record.statusCode = res.statusCode;
        record.durationMs = Math.round((performance.now() - started) * 100) / 100;
        log(`MODULE REQUEST #${record.seq} ${version} ${pathname} -> ${res.statusCode} (${record.durationMs}ms)`);
      });
      res.on('close', () => {
        if (record.statusCode === null) record.statusCode = res.writableEnded ? res.statusCode : 0;
      });
    }

    // ---- 静态资源 ----
    if ((req.method === 'GET' || req.method === 'HEAD')
      && !pathname.startsWith('/__test/')
      && !MODULE_PATH_RE.test(pathname)
      && /\.(html|js|mjs|css)(?:$)/.test(pathname)) {
      res.on('finish', () => log(`ASSET ${pathname} -> ${res.statusCode}`));
    }
    if (req.method === 'GET' || req.method === 'HEAD') {
      serveStatic(req, res, pathname);
    } else {
      jsonResponse(res, 405, { error: 'method not allowed' });
    }
  });

  // 端口被占用时向后尝试，便于并行核验。
  const listen = (portToTry) =>
    new Promise((resolveListen, rejectListen) => {
      const onError = (err) => {
        server.removeListener('listening', onListening);
        if (err.code === 'EADDRINUSE' && portToTry < preferredPort + 20) {
          resolveListen(listen(portToTry + 1));
        } else {
          rejectListen(err);
        }
      };
      const onListening = () => {
        server.removeListener('error', onError);
        resolveListen({ port: server.address().port });
      };
      server.once('error', onError);
      server.once('listening', onListening);
      server.listen(portToTry, host);
    });

  const { port } = await listen(preferredPort);
  const baseUrl = `http://${host}:${port}`;
  log(`static server root=${publicDir}`);
  log(`browser entry: ${baseUrl}/index.html`);
  log(`release control: POST ${baseUrl}/__test/release  {"version":"v2"}`);

  return {
    server,
    port,
    host,
    baseUrl,
    state,
    publicState,
    async close() {
      // 测试客户端（undici）会保留 keep-alive 连接；先销毁全部连接再关闭监听，
      // 保证核验脚本/测试运行器能及时退出。
      if (typeof server.closeAllConnections === 'function') server.closeAllConnections();
      await new Promise((resolveClose) => server.close(resolveClose));
    },
  };
}

/** @typedef {Object} ServerState */
/** @typedef {Object} ModuleRequestRecord */

// 直接运行：npm start
const invokedPath = process.argv[1] ? fileURLToPath(import.meta.url) : '';
if (process.argv[1] && resolve(process.argv[1]) === invokedPath) {
  startServer({ verbose: true }).then((srv) => {
    const shutdown = () => {
      srv.close().then(() => process.exit(0));
    };
    process.on('SIGINT', shutdown);
    process.on('SIGTERM', shutdown);
  }).catch((err) => {
    console.error('[static-server] 启动失败：', err);
    process.exit(1);
  });
}
