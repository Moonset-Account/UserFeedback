/**
 * 服务器冒烟测试（node:test）：验证静态服务、MIME、发行清单动态切换、
 * v1/v2 模块文件可下载、请求计数与控制口。不启动浏览器。
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { startServer, DEFAULT_PUBLIC_DIR } from '../server/static-server.mjs';

test('static server serves entry, modules and release control correctly', async () => {
  const server = await startServer({ port: 0, verbose: false });
  try {
    const get = async (path, init) => {
      const res = await fetch(`${server.baseUrl}${path}`, init);
      const text = await res.text();
      return { status: res.status, contentType: res.headers.get('content-type') || '', text };
    };

    const index = await get('/index.html');
    assert.equal(index.status, 200);
    assert.match(index.contentType, /text\/html/);
    assert.ok(index.text.includes('toolbar-ruler-btn') && index.text.includes('quick-ruler-btn'));

    const pageJs = await get('/app/page.js');
    assert.equal(pageJs.status, 200);
    assert.match(pageJs.contentType, /text\/javascript/);
    assert.ok(pageJs.text.includes('__rulerE2E'));

    const loaderJs = await get('/app/ruler-loader.js');
    assert.equal(loaderJs.status, 200);
    assert.match(loaderJs.contentType, /javascript/);

    const manifestV1 = await get('/release/ruler-release.json');
    assert.equal(manifestV1.status, 200);
    assert.match(manifestV1.contentType, /application\/json/);
    const manifest = JSON.parse(manifestV1.text);
    assert.equal(manifest.current, 'v1');
    assert.equal(manifest.releases.v2.url, '/modules/ruler/v2/ruler.js');

    const v1 = await get('/modules/ruler/v1/ruler.js');
    assert.equal(v1.status, 200, 'v1 资源必须可下载');
    assert.match(v1.contentType, /javascript/);
    assert.ok(v1.text.includes('RULER_V1_EVAL_FAILURE'), 'v1 文件包含顶层求值抛出的标记');
    // 直接以 file:// 求值夹具：v1 顶层 throw 必须以该标记 reject（浏览器内由动态 import 复现同一语义）
    const v1FileUrl = pathToFileURL(resolve(DEFAULT_PUBLIC_DIR, 'modules/ruler/v1/ruler.js')).href;
    await assert.rejects(import(v1FileUrl + `?smoke=${Date.now()}`), /RULER_V1_EVAL_FAILURE/);

    const v2 = await get('/modules/ruler/v2/ruler.js');
    assert.equal(v2.status, 200);
    assert.match(v2.contentType, /javascript/);
    assert.ok(v2.text.includes('ruler-core@2.1.0+synth-uid49679'));
    const v2FileUrl = pathToFileURL(resolve(DEFAULT_PUBLIC_DIR, 'modules/ruler/v2/ruler.js')).href;
    const v2Mod = await import(v2FileUrl + `?smoke=${Date.now()}`);
    assert.equal(v2Mod.RULER_EXPORT_ID, 'ruler-core@2.1.0+synth-uid49679');
    assert.equal(typeof v2Mod.createRuler, 'function');
    assert.equal(v2Mod.createRuler().ticks.length, 21);

    // 路径穿越防护
    const traversal = await get('/../package.json');
    assert.notEqual(traversal.status, 200);

    // 发行切换
    const switched = await fetch(`${server.baseUrl}/__test/release`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ version: 'v2' }),
    });
    assert.equal(switched.status, 200);
    const switchedJson = await switched.json();
    assert.equal(switchedJson.currentVersion, 'v2');

    const manifestV2 = await get('/release/ruler-release.json');
    assert.equal(JSON.parse(manifestV2.text).current, 'v2');

    const state = await (await fetch(`${server.baseUrl}/__test/state`)).json();
    // 冒烟中直接 GET 了两个模块（含带 query 的 import 会额外产生请求）
    assert.ok(state.moduleRequestCount >= 2, `module requests=${state.moduleRequestCount}`);
    assert.ok(state.moduleRequests.some((r) => r.version === 'v1' && r.statusCode === 200));
    assert.ok(state.moduleRequests.some((r) => r.version === 'v2' && r.statusCode === 200));
  } finally {
    await server.close();
  }
});
