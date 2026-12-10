#!/usr/bin/env node
/* 开发用静态服务器入口：复用 tools/server-lib.js。 */
import { createServer } from './server-lib.js';

const port = Number(process.env.PORT || 8123);
const srv = await createServer({ port });
console.log(`校准台已启动: ${srv.origin}/`);
console.log('仅绑定 127.0.0.1。按 Ctrl+C 停止。');

const stop = async () => { await srv.close(); process.exit(0); };
process.on('SIGINT', stop);
process.on('SIGTERM', stop);
