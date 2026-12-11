/**
 * e2e.test.js —— 经真实本地 HTTP 服务的端到端核验（node --test）。
 * 覆盖：静态资源/4096B 资料、样例顺序、37 条回放的真实 fetch 字节与服务端请求计数、
 * 乱序一致性、读者模块图隐私审计、外部 URL 扫描。
 * 与 tests/verify.mjs 覆盖同一组不变量；verify.mjs 是带汇总报告的独立 CLI。
 */
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import { createStaticServer, ROOT } from '../scripts/serve.mjs';
import { routeAlert } from '../src/core.js';
import { createMaterialStore, runReplay, routingProjection } from '../src/replay.js';
import { makeDelayedHttpLoader } from '../src/materials.js';

let server;
let base;
const httpEvents = [];

before(async () => {
  server = createStaticServer(ROOT, (e) => httpEvents.push(e));
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  base = `http://127.0.0.1:${server.address().port}`;
});

after(async () => {
  await new Promise((resolve) => server.close(resolve));
});

async function text(path) {
  const res = await fetch(base + path, { cache: 'no-store' });
  return { status: res.status, body: await res.text() };
}
async function bytes(path) {
  const res = await fetch(base + path, { cache: 'no-store' });
  return { status: res.status, buf: new Uint8Array(await res.arrayBuffer()) };
}

// 服务端 onRequest 埋点在 res 'finish' 时入账，与客户端 body 完成存在事件循环竞态，
// 因此对“回放窗口内的私有请求事件”做短暂轮询等待（最多 1s）。
async function waitForPrivateEvents(snapshot, expected = 2, timeoutMs = 1000) {
  const deadline = Date.now() + timeoutMs;
  let priv = [];
  while (Date.now() < deadline) {
    priv = httpEvents.slice(snapshot).filter((e) => e.path.startsWith('/private/'));
    if (priv.length >= expected) return priv;
    await new Promise((r) => setTimeout(r, 20));
  }
  return priv;
}

test('所有浏览器入口与运行时资源经 HTTP 可达', async () => {
  const paths = ['/', '/index.html', '/reader.html?release=old', '/reader.html?release=new', '/console.html',
    '/tests/browser-tests.html', '/assets/styles.css', '/assets/reader.js', '/assets/console.js',
    '/src/core.js', '/src/replay.js', '/src/materials.js', '/data/alerts.json', '/data/sample-cases.json'];
  for (const p of paths) {
    const r = await text(p.split('?')[0]);
    assert.equal(r.status, 200, `${p} 应 200，实际 ${r.status}`);
  }
});

test('两份私有资料经 HTTP 响应且正文恰好 4096 字节', async () => {
  for (const file of ['old-main.sym', 'new-main.sym']) {
    const r = await bytes(`/private/${file}`);
    assert.equal(r.status, 200);
    assert.equal(r.buf.byteLength, 4096, `${file} 必须恰好 4096B`);
  }
});

test('随题样例序列：无源 → 折页/印章 → 页尾 的可观察顺序', async () => {
  const doc = JSON.parse((await text('/data/sample-cases.json')).body);
  const verdicts = [];
  for (const item of doc.sequence) {
    const row = routeAlert(item.alert);
    assert.equal(row.status, 'ok', `${item.id}: ${row.message}`);
    for (const [k, v] of Object.entries(item.expect)) assert.equal(row[k], v, `${item.id}.${k}`);
    verdicts.push(row.verdict);
  }
  assert.deepEqual(verdicts, ['无源', '折页', '印章', '页尾', '页尾']);
});

test('37 条交错回放：真实 HTTP 计量 2 次响应 / 8192B / 新资料先到，且逐条路由正确', async () => {
  const alerts = JSON.parse((await text('/data/alerts.json')).body);
  assert.equal(alerts.length, 37);
  const snapshot = httpEvents.length;

  const store = createMaterialStore(makeDelayedHttpLoader({ old: 180, new: 30 }, { baseUrl: base }));
  const { rows, metrics } = await runReplay(alerts, { store });
  const byId = Object.fromEntries(rows.map((r) => [r.alertId, r]));

  assert.equal(rows.length, 37);
  assert.ok(rows.every((r) => r.status === 'ok'));
  assert.equal(byId.A01.verdict, '无源');
  assert.equal(byId.A03.verdict, '折页');
  assert.equal(byId.A02.verdict, '印章');
  assert.equal(byId.A04.verdict, '页尾');
  assert.equal(byId.A05.verdict, '页尾');
  assert.equal(byId.A36.row, 12);
  assert.equal(byId.A37.row, 4);
  assert.equal(byId.A37.column, 30);
  assert.ok(rows.every((r) => r.symbolInfo?.found), '符号全部富化命中');

  assert.equal(metrics.loaderCalls, 2);
  assert.equal(metrics.fetchCountByKey.old, 1);
  assert.equal(metrics.fetchCountByKey.new, 1);
  assert.equal(metrics.bytesByKey.old, 4096);
  assert.equal(metrics.bytesByKey.new, 4096);
  assert.equal(metrics.totalBytes, 8192);
  assert.ok(metrics.totalBytes <= 8192);
  assert.deepEqual(metrics.arrivals.map((a) => a.key), ['new', 'old']);

  // 服务端访问日志独立计数（等待 finish 埋点入账）
  const priv = await waitForPrivateEvents(snapshot);
  const oldHits = priv.filter((e) => e.path === '/private/old-main.sym');
  const newHits = priv.filter((e) => e.path === '/private/new-main.sym');
  assert.equal(priv.length, 2, `回放窗口内应有 2 条私有请求事件，实际 ${priv.length}`);
  assert.equal(oldHits.length, 1);
  assert.equal(newHits.length, 1);
  assert.equal(oldHits[0].status, 200);
  assert.equal(newHits[0].status, 200);
  assert.equal(oldHits[0].bytes, 4096);
  assert.equal(newHits[0].bytes, 4096);
  assert.equal(priv.reduce((sum, e) => sum + (e.bytes ?? 0), 0), 8192);

  // 反向到达顺序的纯内存对照
  const revStore = createMaterialStore((key) => new Promise((resolve) => {
    setTimeout(() => resolve({ key, bytes: 4096, symbols: new Map() }), key === 'old' ? 10 : 150);
  }));
  const rev = await runReplay(alerts, { store: revStore });
  assert.deepEqual(rev.metrics.arrivals.map((a) => a.key), ['old', 'new']);
  assert.deepEqual(routingProjection(rows), routingProjection(rev.rows));
});

test('读者页模块图隐私审计：仅 reader.js + core.js，无私有资料加载代码或资源引用', async () => {
  const html = (await text('/reader.html')).body;
  // HTML 中允许出现说明性文字 /private/，但不允许任何资源标签或脚本引用它。
  assert.ok(!/<(?:script|link|img|iframe|audio|video)[^>]*\s(?:src|href)\s*=\s*["'][^"']*\/private\//i.test(html),
    'reader.html 不得用标签加载 /private/ 资源');
  assert.ok(!/materials\.js|replay\.js/.test(html), 'reader.html 不得引用 materials/replay 模块');

  const queue = ['/assets/reader.js'];
  const visited = new Set();
  const graph = [];
  const graphBodies = new Map();
  while (queue.length) {
    const p = queue.shift();
    if (visited.has(p)) continue;
    visited.add(p);
    const r = await text(p);
    assert.equal(r.status, 200, `模块 ${p} 可达`);
    graph.push(p);
    graphBodies.set(p, r.body);
    const specs = [
      ...[...r.body.matchAll(/from\s*['"]([^'"]+)['"]/g)].map((m) => m[1]),
      ...[...r.body.matchAll(/import\s*['"]([^'"]+)['"]/g)].map((m) => m[1]),
    ];
    for (const spec of specs) {
      if (!spec.startsWith('.')) continue;
      const dir = p.split('/').slice(0, -1).join('/');
      const out = [];
      for (const part of `${dir}/${spec}`.split('/')) {
        if (part === '' || part === '.') continue;
        if (part === '..') out.pop();
        else out.push(part);
      }
      queue.push(`/${out.join('/')}`);
    }
  }
  // 模块闭包精确等于两个公开文件：私有资料加载器 / 回放引擎不在读者图中。
  assert.deepEqual(graph.sort(), ['/assets/reader.js', '/src/core.js']);
  for (const [p, body] of graphBodies) {
    assert.ok(!/createMaterialStore|httpLoadMaterial|MATERIAL_CATALOG|runReplay/.test(body),
      `${p} 不得包含私有资料加载/回放代码`);
    assert.ok(!/fetch\s*\([^)]*\/private\//.test(body), `${p} 不得 fetch /private/`);
  }
});

test('静态服务器拦截原始路径穿越请求', async () => {
  const result = await new Promise((resolve) => {
    const req = http.request(
      { host: '127.0.0.1', port: server.address().port, method: 'GET', path: '/../../../../etc/passwd' },
      (res) => {
        let body = '';
        res.on('data', (c) => { body += c; });
        res.on('end', () => resolve({ status: res.statusCode, body }));
      },
    );
    req.on('error', () => resolve({ status: 0, body: '' }));
    req.end();
  });
  assert.ok(result.status === 403 || result.status === 404, `应 403/404，实际 ${result.status}`);
  assert.ok(!result.body.includes('root:'), '不得返回工作区外系统文件内容');
});

test('运行时交付物不含 localhost 以外的 URL', async () => {
  const paths = ['/', '/index.html', '/reader.html', '/console.html', '/tests/browser-tests.html',
    '/assets/styles.css', '/assets/reader.js', '/assets/console.js', '/src/core.js', '/src/replay.js',
    '/src/materials.js', '/data/alerts.json', '/data/sample-cases.json'];
  const bad = [];
  for (const p of paths) {
    const body = (await text(p.split('?')[0])).body;
    for (const m of body.matchAll(/https?:\/\/[^\s"'`)\\]]+/g)) {
      if (!/^https?:\/\/(127\.0\.0\.1|localhost)([:/]|$)/.test(m[0])) bad.push(`${p}:${m[0]}`);
    }
  }
  assert.deepEqual(bad, []);
});
