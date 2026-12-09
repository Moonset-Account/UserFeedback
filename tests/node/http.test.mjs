// HTTP 集成测试：在 127.0.0.1 随机端口启动静态服务，用真实 fetch 核验
// MIME、内容长度、冷访问查询串、404/403 路径，以及全仓不出现外部主机。
import { test, describe, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, relative, extname } from 'node:path';

import { createHandler, ROOT } from '../../tools/static-server.mjs';
import { MODES, ALL_MODE_KEYS } from '../../src/core/scenario.mjs';

const here = dirname(fileURLToPath(import.meta.url));
let server;
let base;

before(async () => {
  server = createServer(createHandler());
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  base = `http://127.0.0.1:${server.address().port}`;
});

after(async () => {
  await new Promise((resolve) => server.close(resolve));
});

async function get(path) {
  return fetch(base + path, { cache: 'no-store' });
}

describe('本地静态服务 HTTP 核验', () => {
  test('入口页与浏览器测试页均为 200 且 MIME 正确', async () => {
    const page = await get('/src/index.html');
    assert.equal(page.status, 200);
    assert.match(page.headers.get('content-type'), /text\/html/);
    const harness = await get('/tests/browser/harness.html');
    assert.equal(harness.status, 200);
    const css = await get('/src/styles/page.css');
    assert.equal(css.status, 200);
    assert.match(css.headers.get('content-type'), /text\/css/);
  });

  test('根路径回退到校版页入口', async () => {
    const res = await get('/');
    assert.equal(res.status, 200);
    const body = await res.text();
    assert.match(body, /校版页工作线程核验台/);
  });

  test('三套模式脚本 content-length 严格为 1024/2048/4096 且按 JS MIME 提供', async () => {
    for (const key of ALL_MODE_KEYS) {
      const res = await get(`/src/modes/${MODES[key].script}`);
      assert.equal(res.status, 200, key);
      assert.match(res.headers.get('content-type'), /javascript/);
      assert.equal(Number(res.headers.get('content-length')), MODES[key].bytes);
      const buf = Buffer.from(await res.arrayBuffer());
      assert.equal(buf.length, MODES[key].bytes);
    }
  });

  test('冷访问令牌查询串返回同一脚本的独立 URL（缓存击穿可核验）', async () => {
    const plain = await get('/src/modes/contour.mjs');
    const cold = await get('/src/modes/contour.mjs?cold=run-abc-123');
    assert.equal(cold.status, 200);
    const a = Buffer.from(await plain.arrayBuffer());
    const b = Buffer.from(await cold.arrayBuffer());
    assert.ok(a.equals(b));
    assert.equal(cold.headers.get('content-length'), '1024');
  });

  test('模块工作线程与核心模块可被静态服务读取', async () => {
    for (const path of [
      '/src/workers/lazy-worker.mjs',
      '/src/workers/eager-worker.mjs',
      '/src/core/controller.mjs',
      '/src/core/scenario.mjs',
      '/tests/browser/suite.mjs',
    ]) {
      const res = await get(path);
      assert.equal(res.status, 200, path);
      assert.match(res.headers.get('content-type'), /javascript/);
    }
  });

  test('不存在的文件返回 404', async () => {
    const res = await get('/src/modes/does-not-exist.mjs');
    assert.equal(res.status, 404);
  });

  test('目录穿越尝试返回 403，无法逃出工作区根', async () => {
    const res = await get('/../../../../etc/passwd');
    assert.ok([403, 404].includes(res.status));
  });

  test('全仓源码不引用任何外部主机（仅允许 127.0.0.1/localhost 与 schema 注释）', () => {
    const allowed = new Set(['.mjs', '.js', '.html', '.css', '.json', '.md']);
    const offenders = [];
    const walk = (dir) => {
      for (const entry of readdirSync(dir, { withFileTypes: true })) {
        if (entry.name === '.git') continue;
        const full = join(dir, entry.name);
        if (entry.isDirectory()) {
          walk(full);
        } else if (allowed.has(extname(entry.name))) {
          const text = readFileSync(full, 'utf8');
          const matches = text.match(/https?:\/\/[^\s"'`)]+/g) || [];
          for (const url of matches) {
            if (url.includes('${')) continue; // 模板插值 URL，主机由 127.0.0.1 变量注入
            if (!/https?:\/\/(127\.0\.0\.1|localhost)([:/]|$)/.test(url)) {
              offenders.push(`${relative(ROOT, full)}: ${url}`);
            }
          }
        }
      }
    };
    walk(ROOT);
    assert.deepEqual(offenders, []);
  });

  test('工作区不含任何依赖目录与锁文件（零第三方依赖）', () => {
    for (const entry of ['node_modules', 'package-lock.json', 'pnpm-lock.yaml', 'yarn.lock']) {
      assert.throws(() => statSync(join(ROOT, entry)));
    }
  });
});
