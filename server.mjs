/* 签收册线上版 · 本地静态服务器(仅 localhost, 不联网)
 * 用法: node server.mjs [端口]          默认 8000, 0 表示随机端口
 * 慢网模拟: 在任意资源 URL 上加查询参数
 *   ?delay=毫秒     延迟响应, 如 /assets/check-view.js?delay=800
 *   ?hang=秒        挂起响应指定秒数, 模拟"资源一直没有响应"
 */
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { extname, join, normalize, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('.', import.meta.url)).replace(/[/\\]+$/, '');
const port = Number(process.argv[2] || 8000);

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.css': 'text/css; charset=utf-8'
};

const server = createServer(async (req, res) => {
  const u = new URL(req.url, 'http://127.0.0.1');
  const delay = Number(u.searchParams.get('delay') || 0);
  const hang = Number(u.searchParams.get('hang') || 0);

  let rel = normalize(decodeURIComponent(u.pathname)).replace(/^([/\\])+/, '');
  if (rel === '' || rel === '.') rel = 'index.html';
  const file = join(root, rel);
  if (file !== root && !file.startsWith(root + sep)) {
    res.writeHead(403).end('forbidden');
    return;
  }

  if (hang > 0) await new Promise((r) => setTimeout(r, hang * 1000));
  if (delay > 0) await new Promise((r) => setTimeout(r, delay));

  try {
    const body = await readFile(file);
    res.writeHead(200, {
      'content-type': MIME[extname(file)] || 'application/octet-stream',
      'content-length': body.length,
      'cache-control': 'no-store'
    });
    res.end(body);
  } catch {
    res.writeHead(404).end('not found');
  }
});

server.listen(port, '127.0.0.1', function () {
  console.log('签收册线上版: http://127.0.0.1:' + this.address().port + '/');
});
