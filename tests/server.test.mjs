// 本地静态服务的集成测试：真实 HTTP 请求（仅 localhost），
// 覆盖正常响应、深色镜像延迟模拟、路径穿越与 404 等边界。
import test from 'node:test';
import assert from 'node:assert/strict';
import { createStaticServer } from '../server.mjs';

const KIB = 1024;

async function withServer(options, fn) {
  const server = createStaticServer({ log() {}, ...options });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  try {
    await fn(base);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
}

test('首页与浅色包正常响应，正文即发布的 6 KiB 包', async () => {
  await withServer({}, async (base) => {
    const home = await fetch(`${base}/`);
    assert.equal(home.status, 200);
    const html = await home.text();
    assert.ok(html.includes('theme-manager.js'), '首页应加载主题管理器');

    const light = await fetch(`${base}/themes/light.css`);
    assert.equal(light.status, 200);
    assert.match(light.headers.get('content-type'), /text\/css/);
    assert.equal(light.headers.get('content-length'), String(6 * KIB));
    const body = await light.arrayBuffer();
    assert.equal(body.byteLength, 6 * KIB, '浅色包正文恰好 6 KiB');
  });
});

test('深色镜像被按住时：首页与浅色照常即回，深色响应延迟到达', async () => {
  await withServer({ slowDarkMs: 250 }, async (base) => {
    const t0 = performance.now();
    const home = await fetch(`${base}/`);
    const light = await fetch(`${base}/themes/light.css`);
    await home.text();
    await light.text();
    const fastMs = performance.now() - t0;
    assert.ok(fastMs < 200, `首屏资源应即回，实际 ${fastMs.toFixed(0)}ms`);

    const t1 = performance.now();
    const dark = await fetch(`${base}/themes/dark.css`);
    assert.equal(dark.status, 200);
    await dark.text();
    const slowMs = performance.now() - t1;
    assert.ok(slowMs >= 240, `深色响应应被按住约 250ms，实际 ${slowMs.toFixed(0)}ms`);
  });
});

test('路径穿越被拒绝，不泄露 site/ 之外的文件', async () => {
  await withServer({}, async (base) => {
    for (const path of ['/../package.json', '/..%2f..%2fpackage.json', '/../server.mjs']) {
      const res = await fetch(`${base}${path}`);
      assert.ok(res.status === 403 || res.status === 404, `${path} 应被拒绝，实际 ${res.status}`);
      await res.text();
    }
  });
});

test('缺失资源返回 404', async () => {
  await withServer({}, async (base) => {
    const res = await fetch(`${base}/themes/grayscale.css`);
    assert.equal(res.status, 404);
    await res.text();
  });
});
