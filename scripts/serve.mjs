#!/usr/bin/env node
/**
 * 零依赖本地静态服务器（仅绑定 loopback，用于打开本项目浏览器入口）。
 * 与 `python3 -m http.server` 等价，但显式给出 .mjs/.js 的 JavaScript MIME，
 * 保证 Chrome 以 ES Module 方式加载 js/*.js 与 tests/*.mjs 时不被 MIME 拦截。
 *
 * 用法：
 *   node scripts/serve.mjs [port]        # 默认 8123，也可用 PORT 环境变量
 *   HOST=0.0.0.0 node scripts/serve.mjs  # 如需局域网（本题默认仅 127.0.0.1）
 *
 * 导出 createStaticServer 供 tests/http-smoke.test.mjs 复用做真实 HTTP 核验。
 */
import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { dirname, join, normalize, extname, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

export const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');

export const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.htm': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.cjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.md': 'text/markdown; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8',
  '.sh': 'text/plain; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
};

/**
 * 创建静态文件服务器（不自动 listen）。路径越界返回 403，缺失返回 404。
 * @param {string} root 静态根目录，默认仓库根。
 */
export function createStaticServer(root = ROOT) {
  return createServer(async (req, res) => {
    try {
      const url = new URL(req.url || '/', 'http://127.0.0.1');
      const urlPath = decodeURIComponent(url.pathname);
      const rel = urlPath === '/' ? '/index.html' : urlPath;
      const filePath = normalize(join(root, rel));
      if (!filePath.startsWith(normalize(root) + sep)) {
        res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('403 Forbidden');
        return;
      }
      const info = await stat(filePath);
      if (info.isDirectory()) {
        const index = join(filePath, 'index.html');
        await stat(index);
        const data = await readFile(index);
        res.writeHead(200, { 'Content-Type': MIME_TYPES['.html'] });
        res.end(data);
        return;
      }
      const data = await readFile(filePath);
      res.writeHead(200, {
        'Content-Type': MIME_TYPES[extname(filePath).toLowerCase()] || 'application/octet-stream',
        'Cache-Control': 'no-cache',
      });
      res.end(data);
    } catch {
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('404 Not Found');
    }
  });
}

function isMainModule() {
  const argv1 = process.argv[1];
  if (!argv1) return false;
  try {
    return pathToFileURL(argv1).href === import.meta.url;
  } catch {
    return false;
  }
}

if (isMainModule()) {
  const port = Number(process.env.PORT || process.argv[2] || 8123);
  const host = process.env.HOST || '127.0.0.1';
  const server = createStaticServer(ROOT);
  server.listen(port, host, () => {
    console.log('==============================================================');
    console.log(' fsync 校屏汇合演练 · 本地静态服务（Node 零依赖）');
    console.log(` 根目录 : ${ROOT}`);
    console.log(` 入口   : http://${host}:${port}/index.html`);
    console.log(` 测试页 : http://${host}:${port}/tests/browser.html`);
    console.log(` 副页   : http://${host}:${port}/secondary.html`);
    console.log(' 按 Ctrl+C 停止');
    console.log('==============================================================');
  });
  server.on('error', (err) => {
    if (err && err.code === 'EADDRINUSE') {
      console.error(`端口 ${port} 已被占用：可使用 PORT=其他端口 node scripts/serve.mjs <端口>`);
    } else {
      console.error(err);
    }
    process.exit(1);
  });
}
