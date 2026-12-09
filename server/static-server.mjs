#!/usr/bin/env node
/*
 * 纯本地静态服务器（仅用 Node 内置模块，无第三方依赖，不发起任何外部请求）。
 * 用法：node server/static-server.mjs [port]   默认 http://127.0.0.1:8123/
 */
import { createServer } from 'node:http';
import { fileURLToPath } from 'node:url';
import { createStaticApp } from './app.mjs';

const root = fileURLToPath(new URL('..', import.meta.url));
const port = Number(process.argv[2] || process.env.PORT || 8123);
const host = '127.0.0.1';
const { handler } = createStaticApp(root);

const server = createServer(handler);
server.listen(port, host, () => {
  console.log(`static server: http://${host}:${port}/ (root ${root})`);
});
process.on('SIGINT', () => server.close(() => process.exit(0)));
