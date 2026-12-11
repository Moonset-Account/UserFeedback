// 只绑定 127.0.0.1 的静态服务器：提供题目入口与合成样例，不做任何出站请求。
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createStaticServer } from '../src/server.js';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const PORT = Number(process.argv[2] || process.env.PORT || 8787);
const HOST = process.env.HOST || '127.0.0.1';

if (HOST !== '127.0.0.1' && HOST !== 'localhost') {
  console.error('拒绝启动：本发布台只允许绑定回环地址（127.0.0.1 / localhost）。');
  process.exit(1);
}

const server = createStaticServer(ROOT);
server.listen(PORT, HOST, () => {
  console.log(`发布台已启动：http://${HOST}:${PORT}/`);
  console.log('按 Ctrl+C 停止。只会读取本仓库文件，不访问网络。');
});
