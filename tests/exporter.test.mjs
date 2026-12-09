// tests/exporter.test.mjs
// 核心转换的真实单元/集成测试（node:test，零依赖）。
// 运行：npm test  或  node --test tests/exporter.test.mjs

import { test, describe } from 'node:test';
import assert from 'node:assert/strict';

import { parseXml, findFirst, XmlParseError } from '../src/xml-lite.js';
import { exportExcerpt, classifyAnnotation, findForbiddenTokens } from '../src/exporter.js';
import {
  allSamples,
  makeMixed24Sample,
  makeMixed37Sample,
  makeSwapFirstSample,
  makeSwapOrderSample,
  makeCrossReadingSwapSample,
  makeSingleSample,
  makeAllSame37Sample,
  makeMixedRecords,
  makeRecord,
  buildSourceXml,
  ENCODING,
  INTERNAL_MARKER_TOKENS,
} from '../src/samples.js';
import { checkExport } from '../src/verify.js';

function run(sample, mode, extra = {}) {
  const result = exportExcerpt(sample.xml, { mode, sampleId: sample.id, ...extra });
  const report = checkExport(result, { records: sample.records, mode, ...(extra.verify || {}) });
  return { result, report };
}

function assertReportPass(report, label) {
  if (!report.allPass) {
    const failed = report.checks.filter((c) => !c.pass)
      .map((c) => `  ✗ ${c.id} ${c.label}\n    ${c.detail}`)
      .join('\n');
    assert.fail(`核验未全部通过（${label}）：\n${failed}`);
  }
}

describe('合成样例本身符合题面域约束', () => {
  for (const sample of allSamples()) {
    test(`${sample.id}: ${sample.label}`, () => {
      assert.ok(sample.records.length >= 1);
      const nums = sample.records.map((r) => Number(r.num));
      if (sample.id.startsWith('mixed')) {
        assert.equal(sample.records.length, sample.id === 'mixed-24' ? 24 : 37);
        for (const n of nums) assert.ok([1, 2, 3].includes(n), `分子越界: ${n}`);
        assert.ok(nums.includes(1) && nums.includes(2) && nums.includes(3), '混排必须含 1/2/3');
      }
      // 源文档确实包含内部字样与内部注释编码（否则泄露测试没有意义）。
      assert.ok(sample.xml.includes('内部校勘备注'));
      assert.ok(sample.xml.includes(ENCODING.internal));
      // 源文档是可解析的 XML，根元素为 textbook-source（根下可能有空白文本节点）。
      const tree = parseXml(sample.xml);
      const rootEl = findFirst(tree, 'textbook-source');
      assert.ok(rootEl, '应能找到根元素 textbook-source');

      for (const r of sample.records) {
        assert.equal(String(r.den), '4');
        assert.ok(r.note.includes('内部校勘'), '每条都应有内部校勘备注');
        assert.ok(r.canary.startsWith('CANARY-COLLATION-'));
        if (sample.id !== 'swap-first-value') {
          assert.match(r.typ, /^\S+\/4$/, `排版读法形状异常: ${r.typ}`);
          assert.match(r.plain, /^\d+ of 4$/i);
        }
      }
      if (sample.id === 'swap-first-value') {
        // 该样例有意交换首式分子槽与排版读法槽，仅首式形状被破坏。
        const first = sample.records[0];
        assert.equal(first.typ, '1');
        assert.equal(first.num, '1/4');
        assert.match(first.plain, /^\d+ of 4$/i);
      }
    });
  }
});

describe('24 / 37 道混排：两种读法均满足全部不变量', () => {
  for (const sample of [makeMixed24Sample(), makeMixed37Sample()]) {
    for (const mode of ['typographic', 'plain']) {
      test(`${sample.id} / ${mode}: 结构核验全通过且说明≤3`, () => {
        const { result, report } = run(sample, mode, {
          verify: { maxDescriptions: sample.capDescriptions },
        });
        assertReportPass(report, `${sample.id}/${mode}`);
        assert.equal(result.descriptions.length, 3);
        const expectedTexts = new Set(sample.records.map((r) => (mode === 'plain' ? r.plain : r.typ)));
        assert.deepEqual(
          new Set(result.descriptions.map((d) => d.text)),
          expectedTexts,
        );
        // 三份说明各自的引用计数之和等于公式数。
        assert.equal(result.descriptions.reduce((s, d) => s + d.count, 0), sample.records.length);
      });
    }
  }

  test('排版读法导出：源码含真实 mfrac 且逐式分子/分母与记录一致', () => {
    const sample = makeMixed24Sample();
    const { result } = run(sample, 'typographic');
    for (const f of result.formulas) {
      const rec = sample.records[f.index];
      assert.equal(f.num, String(rec.num));
      assert.equal(f.den, '4');
      assert.ok(result.documentHtml.includes(
        `<mn>${rec.num}</mn>`,
      ));
    }
  });

  test('选择一种读法后，另一种读法原文不进入导出源码', () => {
    const sample = makeMixed37Sample();
    const typ = run(sample, 'typographic').result;
    const plain = run(sample, 'plain').result;
    for (const r of sample.records) {
      assert.ok(!typ.documentHtml.includes(r.plain), `排版导出泄漏纯文本读法 ${r.plain}`);
      assert.ok(!plain.documentHtml.includes(r.typ), `纯文本导出泄漏排版读法 ${r.typ}`);
    }
    // 所选读法确实出现（去重后的说明节点中）。
    assert.ok(typ.documentHtml.includes('1/4') && typ.documentHtml.includes('3/4'));
    assert.ok(plain.documentHtml.includes('1 of 4') && plain.documentHtml.includes('3 of 4'));
  });

  test('导出源码不含任何内部校勘字样或金丝雀标记', () => {
    const sample = makeMixed37Sample();
    for (const mode of ['typographic', 'plain']) {
      const { result } = run(sample, mode);
      const hits = findForbiddenTokens(result.documentHtml, INTERNAL_MARKER_TOKENS);
      assert.deepEqual(hits, [], `内部标记泄漏: ${hits.join(',')}`);
      for (const rec of sample.records) {
        assert.ok(!result.documentHtml.includes(rec.canary));
        assert.ok(!result.documentHtml.includes(rec.note));
      }
    }
  });
});

describe('调换首次出现的分子和读法：每式仍指回正确说明', () => {
  test('值槽互换样例（排版模式）：首式按自带读法 "1" 关联，其余照常', () => {
    const sample = makeSwapFirstSample();
    const { result, report } = run(sample, 'typographic', {
      verify: { maxDescriptions: 99 }, // 人为制造不一致后不同读法数可为 4
    });
    assertReportPass(report, 'swap-first/typographic');

    const first = result.formulas[0];
    assert.equal(first.id, 'f001');
    assert.equal(first.num, '1/4'); // 分子槽被换成原读法原文
    assert.equal(first.reading, '1'); // 读法槽被换成原分子值
    assert.equal(first.descriptionId, 'pex-desc-t-1'); // 首式读法最先注册
    const target = result.descriptions.find((d) => d.id === first.descriptionId);
    assert.equal(target.text, '1');
    assert.equal(result.documentHtml.includes('aria-describedby="pex-desc-t-1"'), true);

    // 其余 23 式逐式与 ground truth 一致。
    for (let i = 1; i < sample.records.length; i += 1) {
      const f = result.formulas[i];
      const rec = sample.records[i];
      assert.equal(f.reading, rec.typ, `${f.id} 应指向自己的排版读法`);
      const d = result.descriptions.find((x) => x.id === f.descriptionId);
      assert.equal(d.text, rec.typ);
    }
    // 内部备注依然零泄漏。
    assert.deepEqual(findForbiddenTokens(result.documentHtml), []);
  });

  test('值槽互换样例（纯文本模式）：交换发生在排版槽时，纯文本仍为 3 份说明且全对', () => {
    const sample = makeSwapFirstSample();
    const { result, report } = run(sample, 'plain', { verify: { maxDescriptions: 3 } });
    assertReportPass(report, 'swap-first/plain');
    assert.equal(result.descriptions.length, 3);
    assert.equal(result.formulas[0].reading, '1 of 4');
  });

  test('对纯文本读法做同样的首式值槽互换，关联仍然逐式正确', () => {
    const records = makeMixedRecords(12, { seed: 99 });
    const first = records[0];
    const swapped = makeRecord({
      num: first.plain,            // 分子槽 <- '1 of 4'
      den: 4, seq: 0, seed: 99,
      plain: String(first.num),    // 纯文本读法槽 <- '1'
      typ: first.typ,
      note: first.note,
    });
    const xml = buildSourceXml([swapped, ...records.slice(1)], { sampleId: 'swap-plain' });
    const result = exportExcerpt(xml, { mode: 'plain', sampleId: 'swap-plain' });
    const report = checkExport(result, {
      records: [swapped, ...records.slice(1)], mode: 'plain', maxDescriptions: 99,
    });
    assertReportPass(report, 'swap-plain');
    assert.equal(result.formulas[0].reading, '1');
    assert.equal(result.formulas[0].num, '1 of 4');
  });

  test('注释顺序/位置整体打乱：基于 encoding+role 的分类不受顺序影响', () => {
    const sample = makeSwapOrderSample();
    for (const mode of ['typographic', 'plain']) {
      const { result, report } = run(sample, mode, { verify: { maxDescriptions: 3 } });
      assertReportPass(report, `swap-order/${mode}`);
      assert.equal(result.descriptions.length, 3);
    }
  });

  test('首两式读法跨式互换：说明仍只有 3 份，但每式指向自己注释对应的节点', () => {
    const sample = makeCrossReadingSwapSample();
    const { result, report } = run(sample, 'typographic', { verify: { maxDescriptions: 3 } });
    assertReportPass(report, 'cross-swap');
    assert.equal(result.descriptions.length, 3);
    const f0 = result.formulas[0];
    const f1 = result.formulas[1];
    assert.equal(f0.reading, sample.swap.typA); // '2/4'
    assert.equal(f1.reading, sample.swap.typB); // '1/4'
    assert.notEqual(f0.descriptionId, f1.descriptionId);
    const d0 = result.descriptions.find((d) => d.id === f0.descriptionId);
    const d1 = result.descriptions.find((d) => d.id === f1.descriptionId);
    assert.equal(d0.text, '2/4');
    assert.equal(d1.text, '1/4');
    // 共享节点引用计数：'1/4' 现在被第二式及其余 num=1 的公式引用。
    const count1 = result.descriptions.find((d) => d.text === '1/4').count;
    assert.ok(count1 >= 2);
  });
});

describe('边界条件', () => {
  test('单式：整页仅 1 份替代说明', () => {
    const sample = makeSingleSample();
    const { result, report } = run(sample, 'typographic', { verify: { maxDescriptions: 1 } });
    assertReportPass(report, 'single');
    assert.equal(result.descriptions.length, 1);
    assert.equal(result.formulas[0].descriptionId, result.descriptions[0].id);
  });

  test('37 道同分子：去重后仅 1 份说明，37 个 math 全部指向它', () => {
    const sample = makeAllSame37Sample();
    for (const mode of ['typographic', 'plain']) {
      const { result, report } = run(sample, mode, { verify: { maxDescriptions: 1 } });
      assertReportPass(report, `same-37/${mode}`);
      assert.equal(result.descriptions.length, 1);
      assert.equal(result.descriptions[0].count, 37);
      assert.ok(result.formulas.every((f) => f.descriptionId === result.descriptions[0].id));
    }
  });

  test('缺少所选读法注释时报告错误且不编造读法', () => {
    const rec = makeRecord({ num: 1, seq: 0 });
    // 手工构造只有 mfrac + 内部备注的源。
    const xml = [
      '<?xml version="1.0" encoding="UTF-8"?>',
      '<textbook-source>',
      '  <math data-formula-id="f001">',
      '    <semantics>',
      '      <mfrac><mn>1</mn><mn>4</mn></mfrac>',
      `      <annotation encoding="${ENCODING.internal}" data-role="internal-collation">内部校勘备注 x</annotation>`,
      '    </semantics>',
      '  </math>',
      '</textbook-source>',
    ].join('\n');
    const result = exportExcerpt(xml, { mode: 'plain' });
    assert.equal(result.ok, false);
    assert.ok(result.errors.some((e) => e.code === 'MISSING_SELECTED_READING'));
    assert.equal(result.formulas[0].reading, '');
    assert.equal(result.formulas[0].descriptionId, null);
    assert.ok(!/aria-describedby="/.test(result.documentHtml), '无说明时不应生成 aria-describedby 属性');
  });

  test('没有 mfrac 的 math 被记录为跳过，不产生伪造分式', () => {
    const xml = '<textbook-source><math data-formula-id="bad"><semantics><mi>x</mi></semantics></math></textbook-source>';
    const result = exportExcerpt(xml, { mode: 'typographic' });
    assert.equal(result.skippedMath, 1);
    assert.equal(result.formulas.length, 0);
    assert.ok(result.errors.some((e) => e.code === 'NO_MFRAC'));
  });

  test('内部备注中的标记型内容随备注整体移除，不进入导出', () => {
    const note = '内部校勘备注 <script>alert("x")</script> <img src=x onerror=alert(1)> CANARY-EVIL';
    const rec = makeRecord({ num: 2, seq: 0, note });
    const xml = buildSourceXml([rec], { sampleId: 'escape-internal' });
    const result = exportExcerpt(xml, { mode: 'typographic' });
    assert.ok(!result.documentHtml.includes('<script>alert'));
    assert.ok(!result.documentHtml.includes('<img src=x'));
    assert.ok(!result.documentHtml.includes('&lt;script&gt;')); // 备注不落盘，连转义副本也不应有
    assert.ok(!result.documentHtml.includes('CANARY-EVIL'));
    assert.equal(result.descriptions[0].text, '2/4');
  });

  test('所选读法中若含标记特殊字符，输出时按文本转义且不产生新标签/属性注入', () => {
    const weirdReading = '2/4 <b>bold</b> & "q"';
    const rec = makeRecord({ num: 2, seq: 0, typ: weirdReading, plain: '2 of 4' });
    const xml = buildSourceXml([rec], { sampleId: 'escape-reading' });
    const result = exportExcerpt(xml, { mode: 'typographic' });
    assert.ok(result.documentHtml.includes('2/4 &lt;b&gt;bold&lt;/b&gt; &amp; "q"'));
    assert.ok(!result.documentHtml.includes('<b>bold</b>'));
    // 说明 id 由注册表生成而非来自读法文本，读法中的引号不会破坏属性。
    assert.match(result.documentHtml, /id="pex-desc-t-1"[\s\S]*?2\/4 &lt;b&gt;/);
  });

  test('解析器拒绝畸形 XML', () => {
    assert.throws(() => parseXml('<root><a></root>'), XmlParseError);
    assert.throws(() => parseXml(''), XmlParseError);
  });
});

describe('分类器与解析器单元', () => {
  test('classifyAnnotation 按 role/encoding/内容形状分级', () => {
    const mk = (attrs, text = '') => ({ type: 'element', tag: 'annotation', attrs, children: [{ type: 'text', text }] });
    assert.equal(classifyAnnotation(mk({ 'data-role': 'reading-typographic' }, '1/4')), 'typographic');
    assert.equal(classifyAnnotation(mk({ encoding: 'text/plain' }, '1 of 4')), 'plain');
    assert.equal(classifyAnnotation(mk({ encoding: 'application/x-internal-collation' }, 'x')), 'internal');
    assert.equal(classifyAnnotation(mk({}, '2/4')), 'typographic');
    assert.equal(classifyAnnotation(mk({}, '3 of 4')), 'plain');
    assert.equal(classifyAnnotation(mk({}, '随便一段无法识别的文字')), null);
  });

  test('XML 实体与 CDATA/注释处理', () => {
    const tree = parseXml('<r><a title="x &amp; y">1 &lt; 2</a><![CDATA[<raw>]]><!-- c --></r>');
    const a = tree.children[0].children[0];
    assert.equal(a.attrs.title, 'x & y');
    const texts = JSON.stringify(tree);
    assert.ok(texts.includes('1 < 2'));
    assert.ok(texts.includes('<raw>'));
  });
});

describe('性能（本地合成数据）', () => {
  test('37 式导出 + 核验在宽松阈值内完成', () => {
    const sample = makeMixed37Sample();
    const t0 = performance.now();
    const result = exportExcerpt(sample.xml, { mode: 'plain' });
    const report = checkExport(result, { records: sample.records, mode: 'plain', maxDescriptions: 3 });
    const elapsed = performance.now() - t0;
    assertReportPass(report, 'perf-37');
    assert.ok(elapsed < 250, `37 式导出耗时 ${elapsed.toFixed(1)}ms 超过 250ms`);
    // 重复 20 次的吞吐也保持稳定。
    const t1 = performance.now();
    for (let i = 0; i < 20; i += 1) exportExcerpt(sample.xml, { mode: 'typographic' });
    const avg = (performance.now() - t1) / 20;
    assert.ok(avg < 50, `平均每次 ${avg.toFixed(2)}ms 超过 50ms`);
  });
});
