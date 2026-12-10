/**
 * HTTP 集成测试：真实启动 server.js（随机回环端口），用 fetch 走完整协议。
 * 运行：node --test test/http.test.js
 * 重点：
 *  - 索引 API 每页 7 条、末页 3 条、越界 404；
 *  - 公开样例的 HTTP 协议级检索只请求 /api/index?page=0..3，随后只取 35/36 两张缩略图；
 *  - 每个缩略图响应严格 4096 字节；
 *  - /__stats 的服务端计数与实际请求一一对应；
 *  - 静态入口与 ES 模块以正确 MIME 提供。
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { startServer, resetStats, getStats } from '../server.js';
import { retrieve, PAGE_COUNT, THUMB_BYTES } from '../public/js/core.js';

async function withServer(fn) {
  const srv = await startServer({ port: 0, silent: true });
  resetStats();
  try {
    return await fn(srv.baseUrl);
  } finally {
    await srv.close();
  }
}

test('健康检查与索引分页结构（含公开样例页与末页）', async () => {
  await withServer(async (base) => {
    const health = await (await fetch(`${base}/__health`)).json();
    assert.equal(health.ok, true);
    assert.equal(health.pageCount, PAGE_COUNT);
    assert.equal(health.thumbBytes, THUMB_BYTES);

    const p0 = await (await fetch(`${base}/api/index?page=0`)).json();
    assert.equal(p0.pageSize, 7);
    assert.equal(p0.pageCount, 7);
    assert.equal(p0.entries.length, 7);
    assert.deepEqual(p0.entries.map((e) => e.cardNo), [13, 14, 15, 16, 17, 18, 19]);
    // 索引元数据不携带任何图像 URL（图像只能由窗口渲染时按需请求）。
    assert.ok(!('thumbUrl' in p0.entries[0]));
    assert.ok(!('thumb' in p0.entries[0]));

    const p3 = await (await fetch(`${base}/api/index?page=3`)).json();
    assert.deepEqual(p3.entries.map((e) => e.cardNo), [34, 35, 36, 37, 38, 39, 40]);
    assert.equal(p3.entries[1].cardNo, 35);
    assert.equal(p3.entries[2].cardNo, 36);

    const p6 = await (await fetch(`${base}/api/index?page=6`)).json();
    assert.equal(p6.entries.length, 3);
    assert.deepEqual(p6.entries.map((e) => e.cardNo), [55, 56, 57]);

    const outOfRange = await fetch(`${base}/api/index?page=7`);
    assert.equal(outOfRange.status, 404);
    const bad = await fetch(`${base}/api/index?page=abc`);
    assert.equal(bad.status, 400);
  });
});

test('公开样例 HTTP 全流程：索引 4 页 + 缩略图恰好 2 份且各 4096 字节', async () => {
  await withServer(async (base) => {
    const result = await retrieve({
      query: '35',
      fetchIndexPage: async (page) => {
        const res = await fetch(`${base}/api/index?page=${page}`, { cache: 'no-store' });
        assert.equal(res.ok, true);
        return res.json();
      },
    });

    assert.equal(result.status, 'hit');
    assert.deepEqual(result.pages, [0, 1, 2, 3]);
    assert.deepEqual(result.visibleCardNos, [35, 36]);

    // 模拟正确浏览器客户端：窗口确定后才请求这两张缩略图。
    const thumbBytes = [];
    for (const cardNo of result.visibleCardNos) {
      const res = await fetch(`${base}/thumbs/card-${cardNo}.svg`, { cache: 'no-store' });
      assert.equal(res.status, 200);
      assert.equal(res.headers.get('content-type'), 'image/svg+xml; charset=utf-8');
      assert.equal(res.headers.get('content-length'), String(THUMB_BYTES));
      assert.equal(res.headers.get('cache-control'), 'no-store');
      const buf = Buffer.from(await res.arrayBuffer());
      thumbBytes.push(buf.length);
      assert.equal(buf.length, THUMB_BYTES);
      assert.ok(buf.toString('utf8').startsWith('<svg'));
    }
    assert.deepEqual(thumbBytes, [4096, 4096]);

    const stats = getStats();
    assert.deepEqual(stats.indexPages, [0, 1, 2, 3]);
    assert.equal(stats.indexRequests, 4);
    assert.equal(stats.thumbResponses, 2);
    assert.deepEqual(stats.thumbByCard, { 35: 1, 36: 1 });
  });
});

test('边界 HTTP 流程：页末命中 33 仅取 1 张；无命中 999 取 7 页 0 缩略图', async () => {
  await withServer(async (base) => {
    // 页末命中
    resetStats();
    const endHit = await retrieve({
      query: '33',
      fetchIndexPage: async (page) => (await fetch(`${base}/api/index?page=${page}`)).json(),
    });
    assert.deepEqual(endHit.visibleCardNos, [33]);
    for (const cardNo of endHit.visibleCardNos) {
      const res = await fetch(`${base}/thumbs/card-${cardNo}.svg`);
      assert.equal((await res.arrayBuffer()).byteLength, 4096);
    }
    let stats = getStats();
    assert.deepEqual(stats.indexPages, [0, 1, 2]);
    assert.equal(stats.thumbResponses, 1);
    assert.deepEqual(stats.thumbByCard, { 33: 1 });

    // 无命中
    resetStats();
    const none = await retrieve({
      query: '999',
      fetchIndexPage: async (page) => (await fetch(`${base}/api/index?page=${page}`)).json(),
    });
    assert.equal(none.status, 'empty');
    assert.deepEqual(none.pages, [0, 1, 2, 3, 4, 5, 6]);
    stats = getStats();
    assert.equal(stats.indexRequests, 7);
    assert.equal(stats.thumbResponses, 0);
    assert.deepEqual(stats.thumbByCard, {});
  });
});

test('全部 45 张缩略图逐个响应均为 4096 字节且服务端计数精确', async () => {
  await withServer(async (base) => {
    for (let cardNo = 13; cardNo <= 57; cardNo += 1) {
      const res = await fetch(`${base}/thumbs/card-${cardNo}.svg`);
      assert.equal(res.status, 200, `card ${cardNo}`);
      const buf = Buffer.from(await res.arrayBuffer());
      assert.equal(buf.length, 4096, `card ${cardNo} 字节`);
    }
    const stats = getStats();
    assert.equal(stats.thumbResponses, 45);
    assert.equal(Object.keys(stats.thumbByCard).length, 45);
    for (const cardNo of Array.from({ length: 45 }, (_, i) => 13 + i)) {
      assert.equal(stats.thumbByCard[cardNo], 1);
    }
  });
});

test('静态入口与模块资源可通过 HTTP 打开，路径穿越被拒', async () => {
  await withServer(async (base) => {
    const html = await fetch(`${base}/`);
    assert.equal(html.status, 200);
    assert.match(html.headers.get('content-type'), /text\/html/);
    const htmlText = await html.text();
    assert.ok(htmlText.includes('色票检索页'));
    // 入口使用相对路径引用模块（兼容多种静态服务根布局）。
    assert.ok(htmlText.includes('js/app.js'));
    assert.ok(htmlText.includes('styles.css'));

    const app = await fetch(`${base}/js/app.js`);
    assert.equal(app.status, 200);
    assert.match(app.headers.get('content-type'), /text\/javascript/);
    const appText = await app.text();
    assert.ok(appText.includes('retrieve('));

    const core = await fetch(`${base}/js/core.js`);
    assert.equal(core.status, 200);
    assert.match(core.headers.get('content-type'), /text\/javascript/);

    const css = await fetch(`${base}/styles.css`);
    assert.equal(css.status, 200);
    assert.match(css.headers.get('content-type'), /text\/css/);

    const traversal = await fetch(`${base}/../server.js`);
    assert.ok([403, 404].includes(traversal.status));
  });
});

test('计数重置端点 POST /__reset 生效', async () => {
  await withServer(async (base) => {
    await fetch(`${base}/api/index?page=0`);
    await fetch(`${base}/thumbs/card-35.svg`);
    assert.equal(getStats().thumbResponses, 1);
    const reset = await fetch(`${base}/__reset`, { method: 'POST' });
    assert.equal(reset.status, 200);
    const stats = await (await fetch(`${base}/__stats`)).json();
    assert.equal(stats.indexRequests, 0);
    assert.equal(stats.thumbResponses, 0);
    assert.deepEqual(stats.indexPages, []);
  });
});
