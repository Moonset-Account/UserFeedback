import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { transform, parseHtml, findElements, scanForInternalReferences } from '../../src/engine.js';

const root = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const source = await readFile(join(root, 'source', 'manuscript.html'), 'utf8');
const result = transform(source);
const { html, report } = result;

/* ---------- 正常条件：完整源稿 ---------- */

test('正常: 输出为合法 HTML 文档且含标题', () => {
  assert.match(html, /^<!doctype html>/i);
  assert.match(html, /<title>纸的博物志（排印源稿） · 公开节选<\/title>/);
});

test('正常: 37 个段落文字与顺序与源稿完全一致', () => {
  const srcTree = parseHtml(source);
  const outTree = parseHtml(html);
  const srcText = findElements(srcTree, (n) => n.tag === 'p').map((n) =>
    n.children.map((c) => c.raw).join('').trim());
  const outText = findElements(outTree, (n) => n.tag === 'p').map((n) =>
    n.children.map((c) => c.raw).join('').trim());
  assert.equal(outText.length, 37);
  assert.deepEqual(outText, srcText);
});

test('正常: 第 24–37 段交错三色，surface 类周期为 3', () => {
  const expected = ['surface-1', 'surface-2', 'surface-3'];
  for (let n = 24; n <= 37; n++) {
    const info = report.paragraph(n);
    assert.ok(info, `第 ${n} 段存在`);
    assert.equal(info.surface, expected[(n - 24) % 3], `第 ${n} 段`);
  }
});

test('正常: 公开底色规则合计最多 3 条，实际恰好 3 条', () => {
  assert.ok(report.matchedPaperRuleCount <= 3);
  assert.equal(report.matchedPaperRuleCount, 3);
  const ruleCount = (html.match(/\.surface-\d\s*\{\s*background-color/g) || []).length;
  assert.equal(ruleCount, 3);
});

test('正常: 三条底色规则的值与源稿变量解析值逐一相等', () => {
  assert.match(html, /\.surface-1\s*\{\s*background-color:\s*#f4ead5;\s*\}/);
  assert.match(html, /\.surface-2\s*\{\s*background-color:\s*#ead9bd;\s*\}/);
  assert.match(html, /\.surface-3\s*\{\s*background-color:\s*#dfe7e2;\s*\}/);
});

test('数据最小化: 四类内部纹理引用全部进入移除清单', () => {
  const urls = report.removedUrls.map((r) => r.url);
  for (const u of [
    '/internal/alpha.png',
    'http://internal.example/test/grain-beta.png',
    '//intra.sample/gamma.jpg',
    '/internal/delta.svg',
  ]) assert.ok(urls.includes(u), `应移除 ${u}`);
});

test('数据最小化: 内联 data URI 背景图被清除（第 37 段边界）', () => {
  assert.ok(report.removedUrls.some((r) => r.url.startsWith('data:image/gif')));
  assert.ok(!html.includes('data:image/gif'));
  assert.equal(report.paragraph(37).surface, 'surface-2');
  assert.equal(report.paragraph(37).hasImage, true);
});

test('数据最小化: 成品序列化文本零内部地址特征', () => {
  assert.deepEqual(scanForInternalReferences(html), []);
  for (const token of [
    'internal.example', 'intra.sample', '/internal/', 'texture-alpha',
    'texture-beta', 'texture-gamma', '--texture', 'proof-cover',
    'proof-grain', 'proof-web', 'figure-proof',
  ]) assert.ok(!html.includes(token), `不得残留令牌: ${token}`);
});

test('数据最小化: 成品无 url()、无 background-image、无注释、内联样式不含纹理', () => {
  assert.ok(!/url\s*\(/i.test(html));
  assert.ok(!/background-image/i.test(html));
  assert.ok(!html.includes('<!--'));
  // 公开色统一走 surface 类；仅非公开颜色才允许保留内联 style，且其中不得有 url()/var()
  const tree = parseHtml(html);
  const styled = findElements(tree, (n) => n.type === 'element' && 'style' in n.attrs);
  for (const el of styled) {
    assert.ok(!el.attrs.style.includes('url('));
    assert.ok(!el.attrs.style.includes('var('));
    assert.ok(!el.attrs.style.includes('background-image'));
  }
});

test('数据最小化: img 内部 src 移除而 alt/width/height 保留', () => {
  const tree = parseHtml(html);
  const img = findElements(tree, (n) => n.tag === 'img')[0];
  assert.ok(img);
  assert.ok(!('src' in img.attrs));
  assert.equal(img.attrs.alt, '审样纹理插图');
  assert.equal(img.attrs.width, '120');
});

test('防御: 引擎自检违例列表为空', () => {
  assert.deepEqual(report.violations, []);
});

/* ---------- 边界条件 ---------- */

test('边界: 空文档与纯文本输入不抛异常', () => {
  assert.doesNotThrow(() => transform(''));
  const r = transform('<p>只有一段</p>');
  assert.match(r.html, /<!doctype html>/);
  assert.ok(r.html.includes('只有一段'));
});

test('边界: 无样式段落不匹配任何公开规则', () => {
  const r = transform('<html><body><p>素段</p></body></html>');
  assert.equal(r.report.matchedPaperRuleCount, 0);
  // 无元素被打上 surface 类（样式表中存在规则定义不等于“匹配”）
  const tree = parseHtml(r.html);
  const withClass = findElements(tree, (n) => n.type === 'element' && (n.attrs.class || '').startsWith('surface-'));
  assert.equal(withClass.length, 0);
});

test('边界: 非公开底色不冒充公开规则，显式内联保留', () => {
  const r = transform(
    '<html><head><style>.x{background-color:#123456;}</style></head>'
    + '<body><p class="x">异</p></body></html>');
  const tree = parseHtml(r.html);
  const withSurface = findElements(tree, (n) => n.type === 'element' && (n.attrs.class || '').startsWith('surface-'));
  assert.equal(withSurface.length, 0);
  assert.match(r.html, /style="background-color: #123456;"/);
  assert.equal(r.report.blockSeq[0].unapproved, true);
});

test('边界: 未支持的复杂选择器保守不匹配', () => {
  const r = transform(
    '<html><head><style>ul li a{background-color:#f4ead5;}</style></head>'
    + '<body><a>链接</a></body></html>');
  const tree = parseHtml(r.html);
  const withSurface = findElements(tree, (n) => n.type === 'element' && (n.attrs.class || '').includes('surface-1'));
  assert.equal(withSurface.length, 0);
});

test('边界: 注释中的内部地址随注释删除', () => {
  const r = transform('<!-- http://internal.example/test/secret.png --><html><body><p>x</p></body></html>');
  assert.ok(!r.html.includes('secret.png'));
  assert.ok(!r.html.includes('<!--'));
});

test('边界: @media print 内的 gamma 纹理同样被识别并清除', () => {
  assert.ok(report.removedUrls.some((r) => r.url === '//intra.sample/gamma.jpg'));
  assert.ok(!html.includes('@media'));
});

test('边界: 源稿 class 与 style 属性被整体重写，不残留 proof-* 类', () => {
  assert.ok(!/class="[^"]*proof/.test(html));
  const tree = parseHtml(html);
  const styled = findElements(tree, (n) => n.type === 'element' && 'style' in n.attrs);
  for (const el of styled) {
    assert.ok(!el.attrs.style.includes('url('));
    assert.ok(!el.attrs.style.includes('var('));
  }
});
