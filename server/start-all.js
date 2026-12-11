// 同时启动公开站（8080）与内网站（8081），均仅绑定 127.0.0.1。
// 用法：node server/start-all.js
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createStaticServer, listen } from './static-server.js';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '..');

const pub = createStaticServer(resolve(root, 'public-site'));
const internal = createStaticServer(resolve(root, 'internal-site'));

const pubAddr = await listen(pub.server, Number(process.env.PUBLIC_PORT ?? 8080));
const internalAddr = await listen(internal.server, Number(process.env.INTERNAL_PORT ?? 8081));

console.log('公开火焰图（无映射生产入口）:');
console.log(`  http://${pubAddr.host}:${pubAddr.port}/`);
console.log('内网采样定位分析:');
console.log(`  http://${internalAddr.host}:${internalAddr.port}/`);
console.log('\n按 Ctrl+C 停止。');

const shutdown = () => {
  pub.server.close();
  internal.server.close();
  process.exit(0);
};
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
