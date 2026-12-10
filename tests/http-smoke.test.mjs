/**
 * HTTP 静态服务冒烟测试（零依赖，Node 内置 http/fs）：
 *  - 在 127.0.0.1 临时端口启动一个与 `python3 -m http.server` 同语义的静态文件服务；
 *  - 真实发起 fetch 抓取入口页、模块、样式、测试页与第二副页，断言 200 与 MIME；
 *  - 校验 HTML 中引用的本地资源全部存在；
 *  - 校验 js/app.js 中 $('id') 引用的元素 id 在 index.html 中存在（DOM 接线契约）。
 *
 * 运行：node --test tests/http-smoke.test.mjs
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createStaticServer } from '../scripts/serve.mjs';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');

/** 复用 scripts/serve.mjs 的真实静态服务，在临时端口监听。 */
function startStaticServer() {
  const server = createStaticServer(root);
  return new Promise((resolve) => {
    server.listen(0, '127.0.0.1', () => resolve(server));
  });
}

test('HTTP 静态服务：所有入口与资源经 loopback 抓取返回 200 且 MIME 正确', async (t) => {
  const server = await startStaticServer();
  t.after(() => new Promise((resolve) => server.close(resolve)));
  const port = server.address().port;
  const base = `http://127.0.0.1:${port}`;

  const assets = [
    ['/', 'text/html'],
    ['/index.html', 'text/html'],
    ['/secondary.html', 'text/html'],
    ['/tests/browser.html', 'text/html'],
    ['/js/core.js', 'text/javascript'],
    ['/js/app.js', 'text/javascript'],
    ['/js/secondary.js', 'text/javascript'],
    ['/tests/suite.js', 'text/javascript'],
    ['/tests/browser-run.js', 'text/javascript'],
    ['/tests/node.test.mjs', 'text/javascript'],
    ['/css/app.css', 'text/css'],
    ['/README.md', 'text/markdown'],
    ['/package.json', 'application/json'],
    ['/reports/verify-report.json', 'application/json'],
  ];

  for (const [path, mimePrefix] of assets) {
    const res = await fetch(base + path);
    assert.equal(res.status, 200, `${path} 应返回 200`);
    assert.ok(
      (res.headers.get('content-type') || '').includes(mimePrefix),
      `${path} MIME 应含 ${mimePrefix}，实际 ${res.headers.get('content-type')}`,
    );
    const text = await res.text();
    assert.ok(text.length > 0, `${path} 正文非空`);
  }
});

test('资源引用契约：HTML 中 src/href 指向的本地文件全部存在', async () => {
  const htmlFiles = ['index.html', 'secondary.html', 'tests/browser.html'];
  for (const htmlRel of htmlFiles) {
    const html = await readFile(join(root, htmlRel), 'utf8');
    const dir = dirname(join(root, htmlRel));
    const refs = [...html.matchAll(/(?:src|href)="(\.[^"]+)"/g)].map((m) => m[1]);
    assert.ok(refs.length >= 3, `${htmlRel} 至少引用若干本地资源`);
    for (const ref of refs) {
      // 跳过 target=_blank 的页面链接之外的协议/锚点（本项目均为相对路径）。
      if (/^https?:|^#|^mailto:/.test(ref)) continue;
      const target = join(dir, ref.split('?')[0]);
      assert.ok(existsSync(target), `${htmlRel} 引用的 ${ref}（解析为 ${target}）应存在`);
    }
  }
});

test("DOM 接线契约：app.js 中 $(id) 引用的 id 都在 index.html 中声明", async () => {
  const indexHtml = await readFile(join(root, 'index.html'), 'utf8');
  const appJs = await readFile(join(root, 'js/app.js'), 'utf8');
  const ids = new Set([...appJs.matchAll(/\$\('([a-z0-9-]+)'\)/g)].map((m) => m[1]));
  assert.ok(ids.size >= 15, `app.js 应引用足够多的 DOM id，实际 ${ids.size}`);
  const missing = [...ids].filter((id) => !new RegExp(`id="${id}"`).test(indexHtml));
  assert.deepEqual(missing, [], `index.html 缺少 app.js 引用的 id：${missing.join(', ')}`);

  // secondary.js 同理。
  const secondaryHtml = await readFile(join(root, 'secondary.html'), 'utf8');
  const secondaryJs = await readFile(join(root, 'js/secondary.js'), 'utf8');
  const sIds = new Set([...secondaryJs.matchAll(/\$\('([a-z0-9-]+)'\)/g)].map((m) => m[1]));
  const sMissing = [...sIds].filter((id) => !new RegExp(`id="${id}"`).test(secondaryHtml));
  assert.deepEqual(sMissing, [], `secondary.html 缺少 secondary.js 引用的 id：${sMissing.join(', ')}`);
});

test('页面关键题面文本存在于入口 HTML（题面可观察结果可被人工/无头核验）', async () => {
  const indexHtml = await readFile(join(root, 'index.html'), 'utf8');
  for (const needle of [
    '播放题面样例',
    '120',
    '{"r":7}',
    '[[0,9,"新0"],[1,9,"新1"],[2,9,"新2"]]',
    'tests/browser.html',
    'secondary.html',
  ]) {
    assert.ok(indexHtml.includes(needle), `index.html 应包含 ${needle}`);
  }
});
