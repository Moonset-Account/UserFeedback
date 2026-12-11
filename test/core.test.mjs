import test from 'node:test';
import assert from 'node:assert/strict';
import {
  parseXml,
  project,
  projectText,
  deliverToAnotherDocument,
  parseProjectionXml,
  toProjectionXml,
  XmlError,
  LEVEL,
} from '../public/core.js';
import { SAMPLES } from '../public/samples.js';

function runSource(source, options = { defaultLevel: LEVEL.INTERNAL }) {
  const { root } = parseXml(source);
  return project(root, options);
}

function textOf(source, options) {
  return runSource(source, options)
    .paragraphs.map((p) => p.text)
    .join('');
}

test('题面样例：两个公开段落，全文首发尾终', () => {
  const projection = runSource(SAMPLES.spec.source);
  assert.equal(projection.paragraphs.length, 2);
  assert.deepEqual(
    projection.paragraphs.map((p) => p.text),
    ['首发', '尾终'],
  );
  assert.equal(projection.paragraphs.map((p) => p.text).join(''), '首发尾终');
  assert.equal(projection.stats.hiddenTextNodes, 4);
});

test('题面样例的源段落数等于公开段落数（每段都有公开直接文字）', () => {
  const projection = runSource(SAMPLES.spec.source);
  assert.equal(projection.stats.sourceParagraphs, 2);
  assert.equal(projection.stats.projectedParagraphs, 2);
  assert.equal(projection.stats.projectedParagraphs, projection.stats.sourceParagraphs);
});

test('局部收紧：公开外层的内部段文字消失，子段重新授权后恢复', () => {
  const text = textOf(`<doc 授权="公开"><p>甲<段 授权="内部">乙<段 授权="公开" 重新授权="true">丙</段>丁</段>戊</p></doc>`);
  assert.equal(text, '甲丙戊');
});

test('缺 重新授权 的升级被忽略，子树保持内部', () => {
  const projection = runSource(`<doc 授权="公开"><p>前<段 授权="内部">内<段 授权="公开">伪公开</段>禁</段>后</p></doc>`);
  assert.equal(projection.paragraphs[0].text, '前后');
  assert.ok(projection.warnings.some((w) => w.code === 'ignored-escalation'));
});

test('默认根级别为内部，公开段落必须显式重新授权', () => {
  const projection = runSource(`<doc><p>默认不可见</p><p 授权="公开" 重新授权="true">可见</p></doc>`);
  assert.deepEqual(projection.paragraphs.map((p) => p.text), ['可见']);
});

test('无可见文字的段落不生成公开段落节点', () => {
  const projection = runSource(`<doc 授权="公开"><p></p><p>  </p><p><段 授权="内部">全遮</段></p><p>有</p></doc>`);
  assert.deepEqual(projection.paragraphs.map((p) => p.text), ['有']);
  assert.equal(projection.paragraphs.length, 1);
  assert.equal(projection.stats.emptyParagraphs, 3);
});

test('被遮段前后的尾文字全部保留且文序不变', () => {
  const text = textOf(
    `<doc 授权="公开"><p id="m">前<段>甲</段>中<段 授权="内部">遮</段>后<段>乙</段>尾</p></doc>`,
  );
  assert.equal(text, '前甲中后乙尾');
});

test('嵌套内部范围内多层重新授权，只输出公开叶子且顺序正确', () => {
  const text = textOf(
    `<doc 授权="内部"><p 授权="公开" 重新授权="true">甲<段 授权="内部">乙<段 授权="公开" 重新授权="true">丙<段 授权="内部">丁<段 授权="公开" 重新授权="true">戊</段>己</段>庚</段>辛</段>壬</p></doc>`,
  );
  assert.equal(text, '甲丙戊庚壬');
});

test('实体解码与 CDATA 原样保留', () => {
  const text = textOf(SAMPLES.entities.source);
  assert.equal(text, SAMPLES.entities.expected.fullText);
});

test('边界样例的段落数与全文', () => {
  const projection = runSource(SAMPLES.boundary.source);
  assert.equal(projection.paragraphs.length, SAMPLES.boundary.expected.paragraphCount);
  assert.equal(projection.paragraphs.map((p) => p.text).join(''), SAMPLES.boundary.expected.fullText);
});

test('多段样例的段落数与全文', () => {
  const projection = runSource(SAMPLES.nested.source);
  assert.equal(projection.paragraphs.length, SAMPLES.nested.expected.paragraphCount);
  assert.equal(projection.paragraphs.map((p) => p.text).join(''), SAMPLES.nested.expected.fullText);
});

for (const sample of Object.values(SAMPLES)) {
  test(`样例自洽：${sample.label}`, () => {
    const projection = runSource(sample.source);
    assert.equal(projection.paragraphs.length, sample.expected.paragraphCount);
    assert.equal(projection.paragraphs.map((p) => p.text).join(''), sample.expected.fullText);
    const delivery = deliverToAnotherDocument(projection);
    assert.equal(delivery.passed, true, JSON.stringify(delivery.checks));
  });
}

test('不变量：段落节点数 = 含公开直接文字的原段落数', () => {
  const sources = [
    SAMPLES.spec.source,
    SAMPLES.nested.source,
    SAMPLES.boundary.source,
    SAMPLES.entities.source,
    '<doc 授权="公开"><p>a</p><p 授权="内部">b<段>c</段></p><p>d<段 授权="公开" 重新授权="true">e</段></p></doc>',
    '<doc 授权="内部"><p 授权="公开" 重新授权="true">a</p><p>b</p></doc>',
    '<doc><p>a</p></doc>',
  ];
  for (const source of sources) {
    const projection = runSource(source);
    assert.equal(
      projection.paragraphs.length,
      projection.stats.paragraphsWithPublicText,
      `源：${source.slice(0, 40)}`,
    );
    const delivery = deliverToAnotherDocument(projection);
    assert.equal(delivery.receivedCount, projection.stats.paragraphsWithPublicText);
  }
});

test('发往另一文档：段落节点数等于公开段落数，顺序与文字一致', () => {
  const projection = runSource(SAMPLES.boundary.source);
  const delivery = deliverToAnotherDocument(projection, { meta: { source: '测试' } });
  assert.equal(delivery.receivedCount, projection.paragraphs.length);
  assert.equal(delivery.expectedCount, projection.paragraphs.length);
  assert.deepEqual(
    delivery.received.paragraphs.map((p) => p.text),
    projection.paragraphs.map((p) => p.text),
  );
  assert.deepEqual(
    delivery.received.paragraphs.map((p) => p.order),
    projection.paragraphs.map((_, i) => i + 1),
  );
});

test('接收方拒绝嵌套标记，不执行内容', () => {
  assert.throws(
    () => parseProjectionXml('<公开稿><段落 序="1">a<script>b</script></段落></公开稿>'),
    (error) => error instanceof XmlError && error.code === 'bad-projection',
  );
});

test('接收方拒绝未知属性与多余内容', () => {
  assert.throws(() => parseProjectionXml('<公开稿><段落 序="1" x="1">a</段落></公开稿>'), /不支持的属性/);
  assert.throws(() => parseProjectionXml('<公开稿></公开稿>junk'), /多余内容/);
});

test('公开稿往返可逃逸特殊字符', () => {
  const projection = runSource(`<doc 授权="公开"><p>a &lt; b &amp; c &quot; d</p></doc>`);
  const payload = toProjectionXml(projection);
  assert.match(payload, /a &lt; b &amp; c " d/);
  const parsed = parseProjectionXml(payload);
  assert.equal(parsed.paragraphs[0].text, 'a < b & c " d');
});

test('拒绝 DOCTYPE（防御性最小化）', () => {
  assert.throws(
    () => parseXml('<!DOCTYPE doc [<!ENTITY x "y">]><doc/>'),
    (error) => error instanceof XmlError && error.code === 'unsupported-doctype',
  );
});

test('拒绝未知元素与未知属性', () => {
  assert.throws(() => parseXml('<doc><script/></doc>'), /只支持 doc > p > 段/);
  assert.throws(() => parseXml('<doc><p onclick="x">a</p></doc>'), /不支持的属性/);
});

test('拒绝非法授权值与非法布尔值', () => {
  assert.throws(() => parseXml('<doc 授权="秘密"/>'), /只能是“公开”或“内部”/);
  assert.throws(() => parseXml('<doc 授权="公开"><p 重新授权="maybe"/></doc>'), /只能是 true/);
});

test('拒绝标签不匹配与未闭合', () => {
  assert.throws(() => parseXml('<doc><p>a</doc>'), /不匹配/);
  assert.throws(() => parseXml('<doc><p>a</p>'), /缺少结束标签/);
  assert.throws(() => parseXml(''), /文档为空/);
});

test('输入长度上限被强制执行', () => {
  const big = `<doc 授权="公开"><p>${'a'.repeat(200)}</p></doc>`;
  assert.throws(
    () => parseXml(big, { limits: { maxLength: 100 } }),
    (error) => error instanceof XmlError && error.code === 'too-large',
  );
});

test('元素数量上限被强制执行', () => {
  const many = `<doc 授权="公开">${'<p>a</p>'.repeat(50)}</doc>`;
  assert.throws(
    () => parseXml(many, { limits: { maxElements: 10 } }),
    (error) => error instanceof XmlError && error.code === 'too-many-elements',
  );
});

test('嵌套深度上限被强制执行', () => {
  const deep = `<doc 授权="公开"><p>${'<段 授权="内部">'.repeat(20)}${'</段>'.repeat(20)}</p></doc>`;
  assert.throws(
    () => parseXml(deep, { limits: { maxDepth: 8 } }),
    (error) => error instanceof XmlError && error.code === 'too-deep',
  );
});

test('ID 白名单与重复 ID 提示', () => {
  assert.throws(() => parseXml('<doc 授权="公开"><p id="a b">x</p></doc>'), /id 只允许/);
  const projection = runSource('<doc 授权="公开"><p id="x">a</p><p id="x">b</p></doc>');
  assert.ok(projection.warnings.some((w) => w.code === 'duplicate-id'));
});

test('projectText 便捷函数与 project 一致', () => {
  const source = SAMPLES.nested.source;
  assert.equal(projectText(source), runSource(source).paragraphs.map((p) => p.text).join(''));
});

test('性能：1 万段的解析与投影在 3 秒内完成', () => {
  const count = 10_000;
  const body = Array.from({ length: count }, (_, i) => `<p id="p${i}">首${i}<段 授权="内部">遮</段>尾</p>`).join('');
  const source = `<doc 授权="公开">${body}</doc>`;
  const started = performance.now();
  const projection = runSource(source);
  const elapsed = performance.now() - started;
  assert.equal(projection.paragraphs.length, count);
  assert.ok(elapsed < 3000, `耗时 ${elapsed.toFixed(1)}ms 超出预算`);
  assert.equal(projection.paragraphs[count - 1].text, `首${count - 1}尾`);
});
