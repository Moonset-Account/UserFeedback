// 模拟最小 DOM/fetch 环境，实际执行浏览器页面 app.js 的模块逻辑，
// 验证渲染与自检判定在真实代码路径上成立（不依赖无头浏览器、不联网）。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { dirname, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '..');

function makeElement() {
  return {
    textContent: '',
    innerHTML: '',
    className: '',
    title: '',
    value: 'http://127.0.0.1:8080',
    children: [],
    appendChild(child) { this.children.push(child); },
    addEventListener() {},
  };
}

function makeDom() {
  const elements = new Map();
  const document = {
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, makeElement());
      return elements.get(id);
    },
    createElement() { return makeElement(); },
  };
  return { document, elements };
}

// 公开页 fetch：脚本 200、所有 map 路径 404。
function publicFetchLike() {
  return async function fetchLike(url) {
    const u = String(url);
    if (u.endsWith('.map')) return { status: 404, text: async () => '' };
    if (u.includes('shell.js')) {
      const file = u.includes('evening')
        ? 'public-site/evening/shell.js'
        : 'public-site/morning/shell.js';
      const text = await readFile(resolve(root, file), 'utf8');
      return { status: 200, text: async () => text };
    }
    return { status: 404, text: async () => '' };
  };
}

test('公开页 app.js：渲染繁忙格、三方案字节一致、映射探测为 0', async () => {
  const { document, elements } = makeDom();
  const source = await readFile(resolve(root, 'public-site/app.js'), 'utf8');
  globalThis.document = document;
  globalThis.fetch = publicFetchLike();
  let threw = null;
  try {
    const rewritten = source.replace(
      /from '\.\/vendor\/buckets\.js'/,
      `from '${pathToFileURL(resolve(root, 'public-site/vendor/buckets.js')).href}'`,
    );
    const url = 'data:text/javascript;base64,' + Buffer.from(rewritten, 'utf8').toString('base64');
    await import(url);
  } catch (err) {
    threw = err;
  } finally {
    delete globalThis.document;
    delete globalThis.fetch;
  }
  assert.equal(threw, null, threw?.message);

  const grid = elements.get('grid');
  assert.equal(grid.children.length, 4); // 格 0..3
  const busyCells = grid.children.filter((c) => c.className.includes('busy')).map((c) => c.textContent);
  assert.deepEqual(busyCells, ['1', '2']);

  const verdict = elements.get('byte-verdict');
  assert.match(verdict.textContent, /完全相同/);
  assert.equal(verdict.className, 'ok');

  const mapVerdict = elements.get('map-verdict');
  assert.match(mapVerdict.textContent, /映射数均为 0/);
  assert.equal(mapVerdict.className, 'ok');
});

test('内网页 app.js：定位到第 3/9 行、全部自检通过', async () => {
  const { document, elements } = makeDom();
  const fetchLike = async (url) => ({
    status: String(url).endsWith('.map') ? 404 : 200,
    text: async () => '',
  });

  let source = await readFile(resolve(root, 'internal-site/app.js'), 'utf8');
  // 把相对 import 改写为绝对 file URL，使其可在 data URL 模块中解析。
  source = source
    .replace(/from '\.\/vendor\/analyzer\.js'/, `from '${pathToFileURL(resolve(root, 'internal-site/vendor/analyzer.js')).href}'`)
    .replace(/from '\.\/data\/evening-map\.js'/, `from '${pathToFileURL(resolve(root, 'internal-site/data/evening-map.js')).href}'`)
    .replace(/from '\.\/data\/morning-map\.js'/, `from '${pathToFileURL(resolve(root, 'internal-site/data/morning-map.js')).href}'`)
    .replace(/from '\.\/data\/evening-source\.js'/, `from '${pathToFileURL(resolve(root, 'internal-site/data/evening-source.js')).href}'`)
    .replace(/from '\.\/data\/morning-source\.js'/, `from '${pathToFileURL(resolve(root, 'internal-site/data/morning-source.js')).href}'`)
    .replace(/from '\.\/data\/synthetic-reports\.js'/, `from '${pathToFileURL(resolve(root, 'internal-site/data/synthetic-reports.js')).href}'`);

  const url = 'data:text/javascript;base64,' + Buffer.from(source, 'utf8').toString('base64');
  globalThis.document = document;
  globalThis.fetch = fetchLike;
  try {
    await import(url);
  } finally {
    delete globalThis.document;
    delete globalThis.fetch;
  }

  const rows = elements.get('loc-table').innerHTML;
  assert.match(rows, /foldInside/);
  assert.match(rows, /第 3 行/);
  assert.match(rows, /paintInside/);
  assert.match(rows, /第 9 行/);
  assert.match(rows, />624</);
  assert.match(rows, />622</);

  const checks = elements.get('check-list');
  const renderedChecks = checks.children.map((li) => li.innerHTML);
  const failMarks = renderedChecks.filter((html) => html.includes('class="bad"')).length;
  assert.equal(failMarks, 0, '内网页面存在失败自检项');
  // 关键自检项文案均已渲染。
  assert.ok(renderedChecks.some((html) => html.includes('mapping-disabled')));
  assert.ok(renderedChecks.some((html) => html.includes('公开导出不包含任何内部资料')));
  assert.ok(renderedChecks.some((html) => html.includes('重放报告被识别为 duplicate')));
});
