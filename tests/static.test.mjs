/* 静态约束测试: 视图脚本体积、首屏加载清单、本地服务器行为。 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile, stat } from 'node:fs/promises';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const KIB = 1024;

test('普通视图脚本正文恰好 4 KiB, 核对视图脚本正文恰好 18 KiB', async () => {
  const a = await stat(`${ROOT}assets/receipt-view.js`);
  const b = await stat(`${ROOT}assets/check-view.js`);
  assert.equal(a.size, 4 * KIB, `receipt-view.js 应为 4096 字节, 实际 ${a.size}`);
  assert.equal(b.size, 18 * KIB, `check-view.js 应为 18432 字节, 实际 ${b.size}`);
});

test('冷首屏只声明普通视图脚本, 首屏视图脚本正文至多 4 KiB', async () => {
  const html = await readFile(`${ROOT}index.html`, 'utf8');
  const srcs = [...html.matchAll(/<script[^>]+src="([^"]+)"/g)].map((m) => m[1]);
  assert.deepEqual(srcs, ['assets/receipt-view.js'],
    'index.html 不得预先引用核对视图脚本');
  let total = 0;
  for (const s of srcs) total += (await stat(`${ROOT}${s}`)).size;
  assert.ok(total <= 4 * KIB, `首屏视图脚本 ${total} 字节, 超过 4 KiB`);
});

test('本地静态服务器: 页面、视图脚本、数据、慢网参数、404', async (t) => {
  const child = spawn(process.execPath, [`${ROOT}server.mjs`, '0'],
    { stdio: ['ignore', 'pipe', 'pipe'] });
  t.after(() => child.kill());
  const base = await new Promise((resolve, reject) => {
    let buf = '';
    child.stdout.on('data', (d) => {
      buf += d;
      const m = buf.match(/http:\/\/127\.0\.0\.1:\d+\//);
      if (m) resolve(m[0]);
    });
    child.on('error', reject);
    setTimeout(() => reject(new Error('服务器未就绪')), 5000);
  });

  const page = await fetch(base);
  assert.equal(page.status, 200);
  assert.match(await page.text(), /签收册线上版/);

  const rv = await fetch(`${base}assets/receipt-view.js`);
  assert.equal(rv.status, 200);
  assert.equal(Number(rv.headers.get('content-length')), 4 * KIB);
  assert.equal((await rv.arrayBuffer()).byteLength, 4 * KIB);

  const cv = await fetch(`${base}assets/check-view.js`);
  assert.equal(cv.status, 200);
  assert.equal((await cv.arrayBuffer()).byteLength, 18 * KIB);

  const data = await fetch(`${base}data/R7-jia.json`);
  assert.equal(data.status, 200);
  assert.equal((await data.json()).signer, '沈观澜');

  const t0 = Date.now();
  const slow = await fetch(`${base}assets/check-view.js?delay=150`);
  assert.equal(slow.status, 200);
  assert.ok(Date.now() - t0 >= 140, 'delay 参数应延迟响应');
  await slow.arrayBuffer();

  const missing = await fetch(`${base}data/R9-jia.json`);
  assert.equal(missing.status, 404);

  // 目录逃逸: 用原始路径绕过客户端 URL 规范化
  const port = Number(new URL(base).port);
  const escaped = await new Promise((resolve) => {
    import('node:http').then(({ get }) => {
      get({ host: '127.0.0.1', port, path: '/..%2f..%2f..%2fetc/hosts' }, (res) => {
        res.resume();
        resolve(res.statusCode);
      });
    });
  });
  assert.ok([403, 404].includes(escaped), '不得允许目录逃逸');
});
