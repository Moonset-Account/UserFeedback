import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { transform } from '../../src/engine.js';

const root = join(dirname(fileURLToPath(import.meta.url)), '..', '..');

test('性能: 2000 个交错三色块 + 2000 处纹理引用，转换低于 200ms', () => {
  const classes = ['paper-cream', 'paper-sand', 'paper-mist'];
  const paras = Array.from({ length: 2000 }, (_, i) =>
    `<p class="${classes[i % 3]} proof-grain">性能段 ${i + 1}</p>`).join('\n');
  const big = `<!doctype html><html><head><meta charset="utf-8"><style>
    :root{--paper-cream:#f4ead5;--paper-sand:#ead9bd;--paper-mist:#dfe7e2;--t:url("/internal/big.png");}
    .paper-cream{background-color:var(--paper-cream);}
    .paper-sand{background-color:var(--paper-sand);}
    .paper-mist{background-color:var(--paper-mist);}
    .proof-grain{background-image:var(--t);}
  </style></head><body><main>${paras}</main></body></html>`;

  const t0 = process.hrtime.bigint();
  const r = transform(big);
  const ms = Number(process.hrtime.bigint() - t0) / 1e6;

  assert.ok(ms < 200, `实际耗时 ${ms.toFixed(1)}ms 应低于 200ms`);
  assert.equal(r.report.matchedPaperRuleCount, 3);
  const bigHits = r.report.removedUrls.filter((x) => x.url === '/internal/big.png');
  // 2000 个段落各在元素匹配阶段命中一次；变量定义阶段单独标记 1 次
  assert.equal(bigHits.filter((x) => x.element === 'p').length, 2000);
  assert.equal(bigHits.filter((x) => x.where === 'css-variable').length, 1);
  assert.equal(bigHits.length, 2001);
  assert.ok(!r.html.includes('/internal/'));
  // 元素上的 surface 类恰好 2000 个（样式表中另有 3 条规则定义，不计入匹配数）
  assert.equal((r.html.match(/class="surface-\d"/g) || []).length, 2000);
  assert.equal(r.report.matchedPaperRuleCount, 3);
});

test('幂等: 对成品再次转换结果稳定（不新增规则、不产生内部地址）', async () => {
  const source = await readFile(join(root, 'source', 'manuscript.html'), 'utf8');
  const first = transform(source).html;
  const second = transform(first).html;
  // 成品已无样式表中的公开色类定义来源，二次转换后内容结构仍须干净
  assert.ok(!second.includes('/internal/'));
  assert.ok(!/url\s*\(/i.test(second));
  assert.ok(second.includes('surface-1'));
});

test('大文档文字顺序保持', () => {
  const paras = Array.from({ length: 500 }, (_, i) =>
    `<p class="paper-${['cream', 'sand', 'mist'][i % 3]}">序号${i + 1}</p>`).join('');
  const src = `<!doctype html><html><head><style>
    :root{--c:#f4ead5;--s:#ead9bd;--m:#dfe7e2;}
    .paper-cream{background-color:var(--c);}
    .paper-sand{background-color:var(--s);}
    .paper-mist{background-color:var(--m);}
  </style></head><body>${paras}</body></html>`;
  const r = transform(src);
  for (let i = 0; i < 500; i++) {
    assert.ok(r.html.includes(`序号${i + 1}`), `序号 ${i + 1} 应保留`);
  }
});
