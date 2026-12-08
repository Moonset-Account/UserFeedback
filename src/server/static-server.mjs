/**
 * 零依赖本地静态服务器（仅绑定 127.0.0.1，仅供本机预检与浏览器入口使用）。
 *
 * 特性：
 *  - 正确的 MIME（.mjs/.js → text/javascript，保证浏览器 ES Module 可加载）；
 *  - 目录请求返回 index.html 或类 Python http.server 的目录清单（供引擎递归清点）；
 *  - 路径归一化与根目录 containment 校验，拒绝目录穿越；
 *  - 不记录、不上传任何内容，不提供任何外部访问（默认仅回环）。
 */
import http from 'node:http';
import fs from 'node:fs';
import fsp from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export const MIME = Object.freeze({
  '.html': 'text/html; charset=utf-8',
  '.htm': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.cjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.map': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.webp': 'image/webp',
  '.ico': 'image/x-icon',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.ttf': 'font/ttf',
  '.txt': 'text/plain; charset=utf-8',
  '.md': 'text/markdown; charset=utf-8',
  '.xml': 'application/xml; charset=utf-8',
  '.webmanifest': 'application/manifest+json; charset=utf-8',
});

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function renderListing(urlPath, absDir, entries) {
  const rows = entries
    .map((name) => {
      const abs = path.join(absDir, name);
      let isDir = false;
      try { isDir = fs.statSync(abs).isDirectory(); } catch { /* ignore */ }
      const href = encodeURIComponent(name).replace(/%2F/g, '/') + (isDir ? '/' : '');
      const label = escapeHtml(name) + (isDir ? '/' : '');
      return `<li><a href="${href}">${label}</a></li>`;
    })
    .join('\n');
  const parent = urlPath === '/' ? '' : '<li><a href="../">../</a></li>';
  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Directory listing for ${escapeHtml(urlPath)}</title>
<style>body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;margin:2rem;color:#1f2937}ul{line-height:1.8}a{color:#1d4ed8}</style>
</head>
<body>
<h1>Directory listing for ${escapeHtml(urlPath)}</h1>
<hr>
<ul>
${parent}
${rows}
</ul>
<hr>
<p style="color:#6b7280;font-size:12px">release-precheck 本地合成静态服务 · 仅 127.0.0.1</p>
</body>
</html>
`;
}

/**
 * @param {object} opts
 * @param {string} opts.root        静态根目录（绝对路径）
 * @param {string} [opts.host]      默认 127.0.0.1
 * @param {number} [opts.port]      默认 0（随机端口）；CLI 显式传 8123
 * @param {(line:string)=>void} [opts.log]
 * @returns {Promise<{server:http.Server, url:string, port:number, close:()=>Promise<void>}>}
 */
export async function createStaticServer(opts) {
  const root = path.resolve(opts.root);
  const host = opts.host || '127.0.0.1';
  const port = Number(opts.port || 0);
  const log = opts.log || (() => {});

  const server = http.createServer(async (req, res) => {
    try {
      const reqUrl = new URL(req.url || '/', `http://${req.headers.host || '127.0.0.1'}`);
      let pathname = decodeURIComponent(reqUrl.pathname);
      // 防穿越：归一化后必须仍在 root 内。
      const absPath = path.normalize(path.join(root, pathname));
      if (absPath !== root && !absPath.startsWith(root + path.sep)) {
        res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('403 Forbidden');
        return;
      }

      let stat;
      try {
        stat = await fsp.stat(absPath);
      } catch {
        res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8; Cache-Control: no-store' });
        res.end('404 Not Found');
        return;
      }

      if (stat.isDirectory()) {
        const indexFile = path.join(absPath, 'index.html');
        try {
          const indexStat = await fsp.stat(indexFile);
          if (indexStat.isFile()) {
            await serveFile(indexFile, res, reqUrl.pathname.endsWith('/') ? reqUrl.pathname : reqUrl.pathname + '/');
            return;
          }
        } catch { /* 无 index.html → 列目录 */ }
        const names = (await fsp.readdir(absPath)).sort((a, b) => a.localeCompare(b, 'en'));
        const listing = renderListing(reqUrl.pathname, absPath, names);
        res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
        res.end(listing);
        return;
      }

      await serveFile(absPath, res, reqUrl.pathname);
    } catch (err) {
      if (!res.headersSent) {
        res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end(`500 Internal Server Error: ${err && err.message}`);
      }
    }
  });

  await new Promise((resolveListen, rejectListen) => {
    server.once('error', rejectListen);
    server.listen(port, host, resolveListen);
  });

  const address = server.address();
  const actualPort = typeof address === 'object' && address ? address.port : port;
  const url = `http://${host === '[::1]' ? '[::1]' : host}:${actualPort}/`;
  log(`[static] ${url} root=${root}`);

  return {
    server,
    url,
    port: actualPort,
    root,
    async close() {
      await new Promise((resolveClose) => server.close(() => resolveClose()));
    },
  };
}

async function serveFile(absPath, res, urlPath) {
  const ext = path.extname(absPath).toLowerCase();
  const type = MIME[ext] || 'application/octet-stream';
  const data = await fsp.readFile(absPath);
  res.writeHead(200, {
    'Content-Type': type,
    'Content-Length': data.length,
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
    'X-Precheck-Synthetic': 'local-sample',
  });
  res.end(data);
}

// 直接运行时的 CLI 入口：node scripts/serve.mjs [port]
const invokedDirectly = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (invokedDirectly) {
  const scriptDir = path.dirname(fileURLToPath(import.meta.url));
  const workspaceRoot = path.resolve(scriptDir, '..');
  const cliPort = Number(process.env.PORT || process.argv[2] || 8123);
  createStaticServer({ root: workspaceRoot, host: '127.0.0.1', port: cliPort, log: console.log })
    .then((srv) => {
      console.log('浏览器入口：', `${srv.url}index.html`);
      const shutdown = () => { srv.close().then(() => process.exit(0)); };
      process.on('SIGINT', shutdown);
      process.on('SIGTERM', shutdown);
    })
    .catch((err) => {
      console.error('静态服务启动失败：', err.message);
      process.exit(1);
    });
}
