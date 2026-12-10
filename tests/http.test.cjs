'use strict';
// 对 tests/serve.mjs 启动的真实本地 HTTP 静态服务做核验（node --test tests/http.test.mjs）。
const test = require('node:test');
const assert = require('node:assert/strict');
const { startServer, ROOT } = require('./serve.mjs');

let base;
let serverHandle;

test.before(async () => {
  serverHandle = await startServer(0);
  base = serverHandle.url;
});

test.after(async () => {
  await serverHandle.close();
});

test('HTTP 200：入口 index.html 可打开且包含关键挂载点与题面', async () => {
  const res = await fetch(base + 'index.html');
  assert.equal(res.status, 200);
  assert.match(res.headers.get('content-type') || '', /text\/html/);
  const html = await res.text();
  for (const marker of [
    '<!DOCTYPE html>',
    'id="output-canvas"',
    'id="material-canvas"',
    'id="origin-x"',
    'id="origin-y"',
    'id="width"',
    'id="row-rgba-json"',
    './tile-core.js',
    './app.js',
    './styles.css',
    '页面重复铺一块3×2的六色版辊',
    '[160,100,130]',
    'tests/verify.html'
  ]) {
    assert.ok(html.includes(marker), 'index.html 缺少标记: ' + marker);
  }
});

test('HTTP 200：核心与应用脚本以正确 MIME 提供且包含关键实现', async () => {
  const core = await fetch(base + 'tile-core.js');
  assert.equal(core.status, 200);
  assert.match(core.headers.get('content-type') || '', /javascript/);
  const coreText = await core.text();
  assert.ok(coreText.includes('function buildFrameBytes'));
  assert.ok(coreText.includes('WIDTH_MAX = 111'));
  assert.ok(coreText.includes('function mod(n, m)'));

  const app = await fetch(base + 'app.js');
  assert.equal(app.status, 200);
  const appText = await app.text();
  assert.ok(appText.includes('outputCtx.putImageData(imageData, 0, 0)'));
  assert.ok(appText.includes('getImageData(0, y, state.width, 1)'));
  assert.ok(appText.includes('window.TileRoller = api'));

  const css = await fetch(base + 'styles.css');
  assert.equal(css.status, 200);
  assert.match(css.headers.get('content-type') || '', /text\/css/);
});

test('HTTP 200：浏览器测试页与其脚本可访问', async () => {
  const page = await fetch(base + 'tests/verify.html');
  assert.equal(page.status, 200);
  const html = await page.text();
  assert.ok(html.includes('id="app-frame"'));
  assert.ok(html.includes('./verify.js'));

  const js = await fetch(base + 'tests/verify.js');
  assert.equal(js.status, 200);
  const text = await js.text();
  assert.ok(text.includes('__VERIFY_RESULT__'));
  assert.ok(text.includes('PAINT_METHODS'));
});

test('HTTP 200：README 与 package.json 可访问', async () => {
  const readme = await fetch(base + 'README.md');
  assert.equal(readme.status, 200);
  assert.match(readme.headers.get('content-type') || '', /text\/markdown/);
  const pkg = await fetch(base + 'package.json');
  assert.equal(pkg.status, 200);
  const json = await pkg.json();
  assert.equal(json.scripts.test, 'node --test');
});

test('未知路径返回 404', async () => {
  const res = await fetch(base + 'no-such-file-xyz.html');
  assert.equal(res.status, 404);
});

test('路径穿越被拒绝（编码后的 ../ 无法逃出仓库根）', async () => {
  const res = await fetch(base + '%2e%2e%2f%2e%2e%2fetc%2fpasswd');
  assert.ok([403, 404].includes(res.status), 'unexpected status ' + res.status);
});

test('服务器根目录指向 workspace 且为绝对路径', () => {
  assert.ok(ROOT.endsWith('workspace'));
});
