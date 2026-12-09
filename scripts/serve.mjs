#!/usr/bin/env node
/**
 * 本地静态入口：node scripts/serve.mjs [port]
 * 默认端口 8123，仅监听 127.0.0.1。
 * 打开 http://127.0.0.1:8123/index.html 即为主窗入口。
 */

import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { startStaticServer } from './static-server.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '..');
const port = Number(process.env.PORT || process.argv[2] || 8123);

const { server, port: actualPort, baseUrl } = await startStaticServer(root, port);

console.log('');
console.log('  飞书题面 · 同源双窗展签换位 / 换色核验站');
console.log('  ─────────────────────────────────────────────');
console.log(`  根目录   : ${root}`);
console.log(`  主窗入口 : ${baseUrl}/index.html`);
console.log(`  投屏入口 : ${baseUrl}/cast.html  (建议从主窗点“打开投屏窗”)`);
console.log(`  浏览器测试页: ${baseUrl}/tests/browser-tests.html`);
console.log('');
console.log('  按 Ctrl+C 停止服务。');
console.log('');

const shutdown = () => {
  console.log('\n静态服务已停止。');
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(0), 1000).unref();
};
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
