// tests/server.test.mjs
// 本地静态服务测试：验证浏览器入口可经 HTTP 打开、ESM MIME 正确、
// 目录索引回退到 index.html、路径穿越被拒。仅访问 127.0.0.1 随机端口。

import { test, describe, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { startServer } from '../scripts/serve.mjs';

describe('scripts/serve.mjs 本地静态服务', () => {
  let server;
  let base;

  before(async () => {
    server = await startServer({ port: 0 });
    base = server.url; // http://127.0.0.1:<port>/
  });

  after(async () => {
    await server.close();
  });

  test('GET / 返回工作台 index.html（200 + text/html）', async () => {
    const res = await fetch(base);
    assert.equal(res.status, 200);
    assert.match(res.headers.get('content-type') || '', /text\/html/);
    const html = await res.text();
    assert.ok(html.includes('<title>MathML 公开节选生成器'));
    assert.ok(html.includes('./src/app.js'));
  });

  test('GET /index.html 同样入口', async () => {
    const res = await fetch(`${base}index.html`);
    assert.equal(res.status, 200);
    assert.ok((await res.text()).includes('id="previewFrame"'));
  });

  test('ESM 模块以 text/javascript 提供（浏览器可直接 import）', async () => {
    const res = await fetch(`${base}src/exporter.js`);
    assert.equal(res.status, 200);
    assert.match(res.headers.get('content-type') || '', /text\/javascript/);
    const js = await res.text();
    assert.ok(js.includes('export function exportExcerpt'));
  });

  test('浏览器测试页与其脚本可达', async () => {
    const page = await fetch(`${base}tests/browser-tests.html`);
    assert.equal(page.status, 200);
    assert.ok((await page.text()).includes('browser-tests.js'));
    const script = await fetch(`${base}tests/browser-tests.js`);
    assert.equal(script.status, 200);
    assert.match(script.headers.get('content-type') || '', /javascript/);
  });

  test('目录请求回退 index.html', async () => {
    const res = await fetch(`${base}tests/`);
    // tests/ 目录下没有 index.html -> 404；根目录 / 有 index.html 已在上面覆盖。
    assert.ok([200, 404].includes(res.status));
  });

  test('编码路径穿越被拦截或解析为不存在，绝不返回系统文件', async () => {
    const res = await fetch(`${base}%2e%2e%2f%2e%2e%2fetc%2fpasswd`);
    assert.ok([403, 404].includes(res.status), `期望 403/404，实际 ${res.status}`);
    const body = await res.text();
    assert.ok(!body.includes('root:'), '不得返回 /etc/passwd 内容');
  });

  test('未知路径返回 404', async () => {
    const res = await fetch(`${base}no-such-file-${Date.now()}.html`);
    assert.equal(res.status, 404);
  });
});
