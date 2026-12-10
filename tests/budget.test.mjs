// 体积预算与静态约束测试：直接读取发布文件核验，不编造数据。
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

const KIB = 1024;
const read = (rel) => readFile(new URL(rel, import.meta.url));

test('每份主题包正文 ≤ 6 KiB，两套合计 ≤ 12 KiB', async () => {
  const light = await read('../site/themes/light.css');
  const dark = await read('../site/themes/dark.css');
  assert.ok(light.length <= 6 * KIB, `light.css ${light.length}B 超过 6 KiB`);
  assert.ok(dark.length <= 6 * KIB, `dark.css ${dark.length}B 超过 6 KiB`);
  assert.ok(light.length + dark.length <= 12 * KIB, '两套主题合计超过 12 KiB');
});

test('发布镜像规格：每份主题包恰好占满 6 KiB 槽位（边界）', async () => {
  const light = await read('../site/themes/light.css');
  const dark = await read('../site/themes/dark.css');
  assert.equal(light.length, 6 * KIB);
  assert.equal(dark.length, 6 * KIB);
  assert.equal(light.length + dark.length, 12 * KIB);
});

test('黑墨签不跟随主题：主题包不含 ink 规则，基础样式将其固定为黑', async () => {
  const stripComments = (css) => css.replace(/\/\*[\s\S]*?\*\//g, '');
  const light = stripComments((await read('../site/themes/light.css')).toString());
  const dark = stripComments((await read('../site/themes/dark.css')).toString());
  assert.ok(!light.includes('ink'), '浅色包规则不得包含 ink 选择器');
  assert.ok(!dark.includes('ink'), '深色包规则不得包含 ink 选择器');

  const html = (await read('../site/index.html')).toString();
  assert.match(html, /\.ink\s*\{[^}]*#000/, '基础样式必须把黑墨签固定为黑');
});

test('首屏只有浅色包：页面不静态引用深色包，深色仅按需懒取', async () => {
  const html = (await read('../site/index.html')).toString();
  assert.ok(!html.includes('dark.css'), 'HTML 不得出现 dark.css 的静态引用');
  assert.ok(!/<link[^>]*themes\//.test(html), '主题包不得以 <link> 预载，须由管理器按需拉取');
  assert.ok(html.includes("go('col-left', 'light')"), '首屏两栏应请求浅色');
});

test('主题包作用域正确：只染指自己 data-theme 下的元素', async () => {
  const light = (await read('../site/themes/light.css')).toString();
  const dark = (await read('../site/themes/dark.css')).toString();
  for (const [name, css, scope] of [['light', light, '[data-theme="light"]'], ['dark', dark, '[data-theme="dark"]']]) {
    const rules = css.replace(/\/\*[\s\S]*?\*\//g, '').split('}').map((r) => r.trim()).filter(Boolean);
    assert.ok(rules.length > 0, `${name} 包应至少有一条规则`);
    for (const rule of rules) {
      assert.ok(rule.startsWith(scope), `${name} 包规则越界: ${rule.slice(0, 60)}`);
    }
  }
});
