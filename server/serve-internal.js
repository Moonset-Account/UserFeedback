// 内网分析站点入口：托管 internal-site（含 map/源稿/合成报告），
// 与公开站进程、根目录完全分离。仅绑定 127.0.0.1。
// 用法：node server/serve-internal.js  （端口可用 PORT 覆盖，默认 8081）
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createStaticServer, listen } from './static-server.js';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '..', 'internal-site');
const port = Number(process.env.PORT ?? 8081);

const { server } = createStaticServer(root);
const addr = await listen(server, port);
console.log(`[内网站] 分析与内网资料: http://${addr.host}:${addr.port}/`);
