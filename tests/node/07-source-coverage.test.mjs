import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { transform } from '../../src/engine.js';

const root = join(dirname(fileURLToPath(import.meta.url)), '..', '..');

test('源稿全量核对: 每个内部纹理引用点都在移除清单中有对应记录', async () => {
  const source = await readFile(join(root, 'source', 'manuscript.html'), 'utf8');
  const { report } = transform(source);
  const urls = report.removedUrls.map((r) => r.url);

  // 源稿中出现的全部内部/纹理地址（逐一列出，不做模糊匹配）
  const expected = [
    // :root 变量定义（css-variable 阶段）
    '/internal/alpha.png',
    'http://internal.example/test/grain-beta.png',
    '//intra.sample/gamma.jpg',
    // .proof-cover 的 background 简写（header）
    '/internal/alpha.png',
    // 第 10 段 .proof-grain
    'http://internal.example/test/grain-beta.png',
    // @media print 内 .proof-grain（23 段与 10 段都会命中该类规则）
    '//intra.sample/gamma.jpg',
    '//intra.sample/gamma.jpg',
    // 第 23 段 .proof-web
    '/internal/delta.svg',
    // 第 37 段内联 data URI
    (u) => u.startsWith('data:image/gif;base64,'),
    // img src 属性
    '/internal/figure-proof.png',
  ];

  for (const want of expected) {
    const ok = typeof want === 'function'
      ? urls.some((u) => want(u))
      : urls.includes(want);
    assert.ok(ok, `移除清单缺少: ${typeof want === 'function' ? 'data:image/gif' : want}`);
  }

  // 源稿中所有 url(...) 出现次数必须都被记录（变量定义 + 元素匹配，允许重复计数）
  const sourceUrlCount = (source.match(/url\(/g) || []).length;
  const cssRecords = report.removedUrls.filter((r) => r.where.startsWith('css')).length;
  assert.ok(cssRecords >= sourceUrlCount,
    `CSS 移除记录 ${cssRecords} 应不少于源稿 url() 数 ${sourceUrlCount}`);
});

test('源稿全量核对: 成品中每个段落的背景图状态与源稿纹理存在性对应', async () => {
  const source = await readFile(join(root, 'source', 'manuscript.html'), 'utf8');
  const { html, report } = transform(source);
  // 源稿带纹理的段落：10（β）、23（δ）、37（data URI）
  assert.equal(report.paragraph(10).hasImage, true);
  assert.equal(report.paragraph(23).hasImage, true);
  assert.equal(report.paragraph(37).hasImage, true);
  // 但成品里这些段落只剩 surface 类，无任何样式残留
  for (const n of [10, 23, 37]) {
    const info = report.paragraph(n);
    assert.ok(info.surface, `第 ${n} 段保留公开底色`);
    assert.ok(!html.includes('data:image'), 'data URI 不残留');
  }
});
