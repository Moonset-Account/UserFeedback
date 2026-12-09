/**
 * serve.mjs — 零依赖本地静态服务器（仅 localhost）。
 *
 * 用法：
 *   node scripts/serve.mjs            # 默认 127.0.0.1:8123
 *   PORT=9000 node scripts/serve.mjs  # 自定义端口
 *   npm start
 *
 * 浏览器入口：http://127.0.0.1:8123/
 * 浏览器内断言页：http://127.0.0.1:8123/browser/browser-tests.html
 *
 * 也导出 createStaticServer 供测试与 browser-check.mjs 以随机端口启动。
 */

import http from 'node:http';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

export const WORKSPACE_ROOT = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  '..',
);

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.md': 'text/markdown; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
};

/**
 * 创建静态文件 HTTP 服务。
 * @param {string} [root]
 * @returns {http.Server}
 */
export function createStaticServer(root = WORKSPACE_ROOT) {
  const resolvedRoot = path.resolve(root);

  return http.createServer(async (req, res) => {
    try {
      // 注意：不能用 new URL(req.url).pathname 做安全判断——URL 会先把 /../
      // 点段归一化掉，导致穿越检查失效。这里保留原始 pathname 再自行 normalize。
      const rawPathname = (req.url ?? '/').split('?')[0].split('#')[0];
      let pathname = decodeURIComponent(rawPathname);
      if (pathname === '/') pathname = '/index.html';

      // 规范化并禁止逃出工作区根目录（路径穿越防护，仅静态读取）。
      const filePath = path.normalize(path.join(resolvedRoot, pathname));
      if (filePath !== resolvedRoot && !filePath.startsWith(resolvedRoot + path.sep)) {
        res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('403 Forbidden');
        return;
      }

      const data = await readFile(filePath);
      const ext = path.extname(filePath).toLowerCase();
      res.writeHead(200, {
        'Content-Type': MIME[ext] ?? 'application/octet-stream',
        'Cache-Control': 'no-store',
        // 本地开发便利：同源模块脚本无需特殊头。
        'X-Content-Type-Options': 'nosniff',
      });
      res.end(data);
    } catch (error) {
      if (error?.code === 'ENOENT') {
        res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('404 Not Found');
      } else {
        res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end(`500 Internal Server Error: ${error?.message ?? error}`);
      }
    }
  });
}

// 直接运行时启动固定端口服务；被 import 时不监听。
const isMain =
  process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);

if (isMain) {
  const host = process.env.HOST ?? '127.0.0.1';
  const port = Number(process.env.PORT ?? process.argv[2] ?? 8123);
  const server = createStaticServer();
  server.on('error', (error) => {
    if (error.code === 'EADDRINUSE') {
      console.error(`端口 ${port} 已被占用：可改用 PORT=其他端口 node scripts/serve.mjs`);
    } else {
      console.error('静态服务器启动失败：', error);
    }
    process.exit(1);
  });
  server.listen(port, host, () => {
    console.log('────────────────────────────────────────────────────────');
    console.log('  飞书题面实验台 · 本地静态服务已启动（仅 localhost）');
    console.log(`  浏览器入口      : http://${host}:${port}/`);
    console.log(`  浏览器测试页    : http://${host}:${port}/browser/browser-tests.html`);
    console.log(`  工作区根目录    : ${WORKSPACE_ROOT}`);
    console.log('  按 Ctrl+C 停止服务');
    console.log('────────────────────────────────────────────────────────');
  });
}
