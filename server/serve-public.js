// 公开生产站点入口：只托管 public-site，根目录内没有任何 source map。
// 用法：node server/serve-public.js  （端口可用 PORT 覆盖，默认 8080）
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createStaticServer, listen } from './static-server.js';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '..', 'public-site');
const port = Number(process.env.PORT ?? 8080);

const { server } = createStaticServer(root);
const addr = await listen(server, port);
console.log(`[公开站] 仅托管无映射生产脚本: http://${addr.host}:${addr.port}/`);
console.log(`[公开站] 晚刊: /evening/shell.js | 晨刊: /morning/shell.js`);
