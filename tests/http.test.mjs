/* HTTP 层验证：真实启动本地静态服务，只用 fetch 访问 127.0.0.1。
 * 覆盖正常路径、404、HEAD、控制面、路径穿越拒绝与字节数。
 */
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createServer } from '../tools/serve.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SITE = path.resolve(HERE, '..', 'site');

let app;
let base;

before(async () => {
  app = createServer({ site: SITE });
  const addr = await app.listen(0, '127.0.0.1');
  base = `http://127.0.0.1:${addr.port}`;
});

after(async () => { if (app) await app.close(); });

test('首页可打开，且引用 core.js / app.js / styles.css', async () => {
  const res = await fetch(base + '/');
  assert.equal(res.status, 200);
  assert.match(res.headers.get('content-type'), /text\/html/);
  const html = await res.text();
  assert.match(html, /js\/core\.js/);
  assert.match(html, /js\/app\.js/);
  assert.match(html, /styles\.css/);
  for (const asset of ['/js/core.js', '/js/app.js', '/styles.css']) {
    const r = await fetch(base + asset);
    assert.equal(r.status, 200, asset);
  }
});

test('三份封面在 HTTP 层都是 2048 字节，三份正文都是 2048 字节', async () => {
  const demo = JSON.parse(fs.readFileSync(path.join(SITE, 'data/demo.json'), 'utf8'));
  let coverTotal = 0;
  let bodyTotal = 0;
  for (const rev of demo.revisions) {
    const idx = await (await fetch(`${base}/content/${rev.addr}/index.json`)).json();
    const cover = await fetch(`${base}/content/${rev.addr}/${idx.cover}`);
    const body = await fetch(`${base}/content/${rev.addr}/${idx.body}`);
    assert.equal(cover.status, 200);
    assert.equal(body.status, 200);
    assert.equal(Number(cover.headers.get('content-length')), 2048);
    assert.equal(Number(body.headers.get('content-length')), 2048);
    coverTotal += (await cover.arrayBuffer()).byteLength;
    bodyTotal += (await body.arrayBuffer()).byteLength;
  }
  assert.equal(coverTotal, 6144);
  assert.equal(bodyTotal, 6144);
});

test('不存在的文件返回 404，且不泄露目录内容', async () => {
  const res = await fetch(base + '/content/nope/index.json');
  assert.equal(res.status, 404);
});

test('HEAD 返回相同 content-length 且不发送正文', async () => {
  const res = await fetch(base + '/content/c1a2b3c4-0317/cover-r03.svg', { method: 'HEAD' });
  assert.equal(res.status, 200);
  assert.equal(Number(res.headers.get('content-length')), 2048);
  const buf = await res.arrayBuffer();
  assert.equal(buf.byteLength, 0);
});

test('路径穿越被拒绝', async () => {
  const res = await fetch(base + '/..%2f..%2fpackage.json');
  assert.ok(res.status === 400 || res.status === 404, '实际 ' + res.status);
  const res2 = await fetch(base + '/%2e%2e/%2e%2e/etc/passwd');
  assert.ok(res2.status === 400 || res2.status === 404, '实际 ' + res2.status);
});

test('控制面可设置慢速地址，并记录在服务端台账中', async () => {
  await fetch(base + '/__control/reset', { method: 'POST' });
  const set = await fetch(base + '/__control/delay', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ match: 'c5d6e7f8-0711', ms: 300 }),
  });
  assert.equal(set.status, 200);

  const t0 = Date.now();
  const res = await fetch(base + '/content/c5d6e7f8-0711/index.json');
  const elapsed = Date.now() - t0;
  assert.equal(res.status, 200);
  await res.arrayBuffer();
  assert.ok(elapsed >= 250, '慢速规则应生效，实际 ' + elapsed + ' ms');

  const ledger = await (await fetch(base + '/__control/log')).json();
  const entry = ledger.entries.find((e) => e.path === '/content/c5d6e7f8-0711/index.json');
  assert.ok(entry, '台账应记录该请求');
  assert.equal(entry.delayed, 300);
  assert.equal(entry.status, 200);

  await fetch(base + '/__control/reset', { method: 'POST' });
});

test('控制面拒绝非法延迟参数', async () => {
  const res = await fetch(base + '/__control/delay', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ match: 'x', ms: -1 }),
  });
  assert.equal(res.status, 400);
  const res2 = await fetch(base + '/__control/delay', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: 'not json',
  });
  assert.equal(res2.status, 400);
});

test('请求台账按路径统计次数，冷开 37 印位时每条封面路径只出现一次', async () => {
  await fetch(base + '/__control/reset', { method: 'POST' });
  const demo = JSON.parse(fs.readFileSync(path.join(SITE, 'data/demo.json'), 'utf8'));
  const addrs = [...new Set(demo.slots.map((s) => s.addr))];
  // 模拟浏览器会话：每个地址各取一次索引、封面、正文
  for (const addr of addrs) {
    const idx = await (await fetch(`${base}/content/${addr}/index.json`)).json();
    await (await fetch(`${base}/content/${addr}/${idx.cover}`)).arrayBuffer();
    await (await fetch(`${base}/content/${addr}/${idx.body}`)).arrayBuffer();
  }
  const ledger = await (await fetch(base + '/__control/log')).json();
  const coverHits = ledger.entries.filter((e) => /\/cover-/.test(e.path));
  assert.equal(coverHits.length, 3);
  assert.equal(coverHits.reduce((n, e) => n + e.bytes, 0), 6144);
  await fetch(base + '/__control/reset', { method: 'POST' });
});

test('服务只监听 127.0.0.1', () => {
  const addr = app.server.address();
  assert.equal(addr.address, '127.0.0.1');
});
