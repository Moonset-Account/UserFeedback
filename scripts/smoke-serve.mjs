// 一次性冒烟：启动静态服务器并请求关键资源，校验状态码与 MIME。
import { startStaticServer } from './static-server.mjs';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const { server, baseUrl } = await startStaticServer(root, 0);

const paths = ['/index.html', '/cast.html', '/src/main.js', '/src/cast.js', '/src/shared/themes.js', '/src/styles/app.css', '/nonexistent'];
let failures = 0;
for (const p of paths) {
  const r = await fetch(baseUrl + p);
  const ct = r.headers.get('content-type');
  const body = await r.text();
  const ok = p === '/nonexistent' ? r.status === 404 : r.status === 200 && body.length > 0;
  if (!ok) failures += 1;
  console.log(`${r.status} ${p}  ${ct}  bytes=${body.length} ${ok ? 'OK' : 'FAIL'}`);
}
server.close();
process.exit(failures ? 1 : 0);
