import test from 'node:test';
import assert from 'node:assert/strict';
import {
  parseStyleSheet, resolveVariables, normalizeColor, extractUrls,
  parseHtml, findElements, serialize, isInternalUrl, scanForInternalReferences,
  transform, DEFAULT_CONFIG,
} from '../../src/engine.js';

test('CSS: @media 嵌套规则解析并保留 media 标记', () => {
  const rules = parseStyleSheet(
    '@media print { .g { background-image: var(--t); } }');
  const g = rules.find((r) => r.selector === '.g');
  assert.ok(g);
  assert.equal(g.media, 'print');
  assert.ok(g.declarations.has('background-image'));
});

test('CSS: 多选择器拆分为独立规则，注释被剥离', () => {
  const rules = parseStyleSheet(
    '/* secret: http://internal.example/test/x.png */ .a, .b { color: red; }');
  const selectors = rules.map((r) => r.selector);
  assert.deepEqual(selectors, ['.a', '.b']);
});

test('变量: 嵌套 var() 与 fallback', () => {
  const vars = new Map([['--a', 'var(--b)'], ['--b', '#fff']]);
  assert.equal(resolveVariables('var(--a)', vars), '#fff');
  assert.equal(resolveVariables('var(--missing, #000)', vars), '#000');
});

test('颜色: hex 缩写、rgb、命名色处理', () => {
  assert.equal(normalizeColor('#FFF'), '#ffffff');
  assert.equal(normalizeColor('rgb(223, 231, 226)'), '#dfe7e2');
  assert.equal(normalizeColor('serif'), null);
});

test('URL 提取: 引号/无引号/多值', () => {
  assert.deepEqual(extractUrls('url("/a.png")'), ['/a.png']);
  assert.deepEqual(extractUrls("url('/b.png')"), ['/b.png']);
  assert.deepEqual(extractUrls('url(/c.png)'), ['/c.png']);
  assert.deepEqual(
    extractUrls('url("/a.png"), url("http://x/y.png")'),
    ['/a.png', 'http://x/y.png'],
  );
});

test('URL 提取: data URI（含冒号）完整提取，声明切分不被截断', () => {
  const dataUri = 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7';
  const extracted = extractUrls(`background-image: url(${dataUri});`);
  assert.equal(extracted.length, 1);
  assert.equal(extracted[0], dataUri);
  assert.ok(extracted[0].startsWith('data:image/gif'));
});

test('URL 提取: 括号深度扫描可处理含嵌套括号的值', () => {
  const extracted = extractUrls('url(data:font/woff2;base64,ABC(a)DEF)');
  assert.equal(extracted.length, 1);
  assert.equal(extracted[0], 'data:font/woff2;base64,ABC(a)DEF');
});

test('回归: 内联 data URI 中含分号时不被声明切分截断', () => {
  const fullUri = 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7';
  const src = `<html><body><p style="background-image: url(${fullUri}); background-color: #ead9bd;">x</p></body></html>`;
  const { html, report } = transform(src);
  const record = report.removedUrls.find((r) => r.url.startsWith('data:image/gif'));
  assert.ok(record, 'data URI 应进入移除清单');
  assert.equal(record.url, fullUri, '必须保留完整 data URI 而非被分号截断');
  assert.ok(!html.includes('base64'), '成品中不得残留 base64 内容');
  assert.ok(html.includes('surface-2'), '沙色底色仍应保留');
});

test('URL 提取: 无 url() 的普通声明返回空数组', () => {
  assert.deepEqual(extractUrls('background-color: #f4ead5'), []);
  assert.deepEqual(extractUrls(''), []);
});

test('内部地址识别: 三种形态', () => {
  assert.ok(isInternalUrl('/internal/alpha.png'));
  assert.ok(isInternalUrl('http://internal.example/test/grain-beta.png'));
  assert.ok(isInternalUrl('//intra.sample/gamma.jpg'));
  assert.ok(!isInternalUrl('https://example.com/public.png'));
  assert.ok(!isInternalUrl('data:image/png;base64,AAAA'));
});

test('HTML 解析: 结构/属性/注释/嵌套同名标签', () => {
  const tree = parseHtml(
    '<main><p class="a" data-x="1">甲<b>乙</b></p><!-- c --><p>丁</p></main>');
  const ps = findElements(tree, (n) => n.tag === 'p');
  assert.equal(ps.length, 2);
  assert.equal(ps[0].attrs.class, 'a');
  assert.equal(ps[0].attrs['data-x'], '1');
  assert.equal(serialize(tree), '<main><p class="a" data-x="1">甲<b>乙</b></p><p>丁</p></main>');
});

test('HTML 解析: void 元素不进栈', () => {
  const tree = parseHtml('<div><img src="/internal/x.png" alt="图"><p>文</p></div>');
  const img = findElements(tree, (n) => n.tag === 'img')[0];
  assert.equal(img.void, true);
  const p = findElements(tree, (n) => n.tag === 'p')[0];
  assert.equal(p.children[0].raw, '文');
});

test('扫描: 内部特征在文本中可被检出（用于成品反向核验）', () => {
  const hits = scanForInternalReferences(
    'x /internal/a.png y http://internal.example/test/z.png w //intra.sample/q.jpg');
  assert.equal(hits.length, 3);
  assert.deepEqual(scanForInternalReferences('干净文本 #f4ead5'), []);
});

test('配置: 公开色恰好三种', () => {
  assert.equal(DEFAULT_CONFIG.approvedColors.length, 3);
});
