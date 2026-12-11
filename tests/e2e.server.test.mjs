// HTTP 端到端合约测试：在随机端口启动 tools/serve.mjs，验证静态服务、MIME、
// 合成资源可访问、路径穿越防护。运行：node --test tests/e2e.server.test.mjs
// （不属于 npm test 默认快速套件；默认套件仅 tests/core.test.mjs）。

import { test, describe, before, after } from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { startServer, ROOT } from '../tools/serve.mjs';

let server;
let base;

before(async () => {
  server = await startServer({
    port: 0,
    host: '127.0.0.1',
    logFile: path.join(ROOT, 'logs', 'e2e-access.jsonl')
  });
  const port = server.address().port;
  base = `http://127.0.0.1:${port}`;
});

after(async () => {
  await new Promise((resolve) => server.close(resolve));
});

async function get(pathname, init) {
  const response = await fetch(base + pathname, init);
  const text = await response.text();
  return { status: response.status, text, headers: response.headers };
}

describe('静态服务 HTTP 合约', () => {
  test('入口与自测页 200 且内容正确', async () => {
    const index = await get('/index.html');
    assert.equal(index.status, 200);
    assert.ok(index.text.includes('./src/ui/app.js'));
    assert.ok(index.text.includes('试映页'));
    assert.ok(!/data\/subtitles\/internal/.test(index.text));

    const testsPage = await get('/tests/browser-tests.html');
    assert.equal(testsPage.status, 200);
    assert.ok(testsPage.text.includes('./browser-tests.js'));
  });

  test('ES 模块以 JavaScript MIME 提供', async () => {
    const mod = await get('/src/core/controller.js');
    assert.equal(mod.status, 200);
    assert.match(mod.headers.get('content-type'), /javascript/);
    const app = await get('/src/ui/app.js');
    assert.match(app.headers.get('content-type'), /javascript/);
    const css = await get('/src/ui/styles.css');
    assert.match(css.headers.get('content-type'), /text\/css/);
  });

  test('全部合成数据与源码资源可访问且 JSON 合法', async () => {
    const assets = [
      '/data/manifest.json',
      '/data/sessions/show-01.json',
      '/data/sessions/show-02.json',
      '/data/subtitles/external/cues.part1.json',
      '/data/subtitles/external/cues.part2.json',
      '/data/subtitles/internal/show-01.review.json',
      '/data/subtitles/internal/show-02.review.json',
      '/tests/browser-tests.js',
      '/tools/serve.mjs'
    ];
    for (const asset of assets) {
      const res = await get(asset);
      assert.equal(res.status, 200, `${asset} -> ${res.status}`);
      if (asset.endsWith('.json')) {
        assert.doesNotThrow(() => JSON.parse(res.text), `${asset} 必须是合法 JSON`);
      }
    }
  });

  test('路径穿越与缺失资源被正确拒绝', async () => {
    const traversal = await get('/..%2f..%2f..%2fetc%2fpasswd');
    assert.ok(traversal.status === 403 || traversal.status === 404, `穿越状态 ${traversal.status}`);
    const missing = await get('/data/does-not-exist.json');
    assert.equal(missing.status, 404);
  });

  test('访问日志记录请求且包含路径字段（服务端核验证据）', async () => {
    await get('/data/manifest.json');
    // 日志为异步追加，稍等后读取
    await new Promise((r) => setTimeout(r, 120));
    const { readFile } = await import('node:fs/promises');
    const logPath = path.join(ROOT, 'logs', 'e2e-access.jsonl');
    const log = await readFile(logPath, 'utf8');
    assert.ok(log.includes('/data/manifest.json'));
    const records = log.trim().split('\n').map((line) => JSON.parse(line));
    assert.ok(records.every((r) => typeof r.status === 'number' && r.path));
  });
});
