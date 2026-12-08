#!/usr/bin/env node
/**
 * 本地静态服务启动器：以工作区根目录为静态根，仅监听 127.0.0.1。
 * 用法：node scripts/serve.mjs [端口]   （默认 8123；也可用 PORT=xxxx）
 * 浏览器入口：http://127.0.0.1:8123/index.html
 *
 * 也可以不使用本脚本，直接在工作区根目录运行：
 *   python3 -m http.server 8123 --bind 127.0.0.1
 */
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createStaticServer } from '../src/server/static-server.mjs';

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const workspaceRoot = path.resolve(scriptDir, '..');
const port = Number(process.env.PORT || process.argv[2] || 8123);

const srv = await createStaticServer({ root: workspaceRoot, host: '127.0.0.1', port, log: console.log });

console.log('');
console.log('发布预检台浏览器入口：');
console.log(`  ${srv.url}index.html`);
console.log('样例配置：');
console.log(`  ${srv.url}samples/precheck.config.json`);
console.log('');
console.log('按 Ctrl+C 停止服务。');

const shutdown = () => {
  srv.close().then(() => process.exit(0));
};
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
