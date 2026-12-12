/*
 * 静态服务器的 Node 内置测试（无需第三方依赖）。
 * 只验证本地 HTTP 入口本身：首页、静态资源 MIME、测试页可达、路径越界被拒。
 * 运行：node --test tests/serve.test.mjs
 */
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from '../scripts/serve.mjs';

let server;
let base;

before(async () => {
  server = createServer();
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  base = `http://127.0.0.1:${server.address().port}`;
});

after(async () => {
  await new Promise((resolve) => server.close(resolve));
});

test('GET / 返回入口 index.html（含两个编辑器与盖章按钮）', async () => {
  const res = await fetch(base + '/');
  assert.equal(res.status, 200);
  assert.match(res.headers.get('content-type') || '', /text\/html/);
  const html = await res.text();
  assert.match(html, /id="frontEditor"/);
  assert.match(html, /id="backEditor"/);
  assert.match(html, /id="stampBtn"/);
});

test('GET /app.js 以 JavaScript MIME 返回且包含核心实现', async () => {
  const res = await fetch(base + '/app.js');
  assert.equal(res.status, 200);
  assert.match(res.headers.get('content-type') || '', /javascript/);
  const js = await res.text();
  assert.match(js, /execCommand\('insertHTML'/);
  assert.match(js, /CarbonCopy/);
});

test('GET /styles.css 可达', async () => {
  const res = await fetch(base + '/styles.css');
  assert.equal(res.status, 200);
  assert.match(res.headers.get('content-type') || '', /text\/css/);
});

test('浏览器测试页与套件可达', async () => {
  const page = await fetch(base + '/tests/browser-tests.html');
  assert.equal(page.status, 200);
  assert.match(await page.text(), /browser-suite\.js/);
  const suite = await fetch(base + '/tests/browser-suite.js');
  assert.equal(suite.status, 200);
  assert.match(await suite.text(), /__BROWSER_TEST_REPORT__/);
});

test('路径越界（../）不会读到工作区外文件', async () => {
  const res = await fetch(base + '/../../../../etc/passwd');
  assert.ok([403, 404].includes(res.status), '应返回 403/404，实际 ' + res.status);
  const body = await res.text();
  assert.ok(!body.includes('root:'), '不得返回 /etc/passwd 内容');
});

test('不存在的资源返回 404', async () => {
  const res = await fetch(base + '/no-such-file-' + Date.now() + '.js');
  assert.equal(res.status, 404);
});
