// =============================================================================
// tests/core.test.mjs —— 核心逻辑真实测试（node:test，零依赖）
// 运行：node --test tests/core.test.mjs  或  npm test
// 覆盖：题面正常路径（24 位置 / 8 分读 / 两处生物 / 原生 ruby 结构 /
//       半角括号纯文本 / 128 元素上限 / 数据最小化）与边界、防御、性能条件。
// =============================================================================

import { describe, test } from 'node:test';
import assert from 'node:assert/strict';

import { SAMPLE_DATA } from '../src/data/sample.js';
import {
  RUBY_CAP_ELEMENTS,
  buildExportPayloads,
  buildPlan,
  collectInternalOnlyStrings,
  countOpeningTags,
  escapeHtml,
  extractParenthesizedReadings,
  planToHtmlFragment,
  planToPlainText
} from '../src/ruby/core.js';
import {
  cloneSample,
  collectWordSegments,
  emptyData,
  hostileTextData,
  singleOccurrenceData,
  stressData
} from './fixtures.mjs';

const SPLIT_IDS = ['o05', 'o08', 'o11', 'o14', 'o17', 'o19', 'o21', 'o23'];

function countOccurrences(haystack, needle) {
  if (!needle) return 0;
  return haystack.split(needle).length - 1;
}

function rubySegments(plan) {
  const out = [];
  for (const paragraph of plan.paragraphs) {
    for (const segment of paragraph.segments) {
      if (segment.kind === 'ruby') out.push(segment);
    }
  }
  return out;
}

describe('随题合成样例 —— 题面正常路径', () => {
  const words = collectWordSegments(SAMPLE_DATA);
  const plan = buildPlan(SAMPLE_DATA);
  const txt = planToPlainText(plan);
  const html = planToHtmlFragment(plan);
  const payloads = buildExportPayloads(plan);

  test('上限常量为题面规定的 128', () => {
    assert.equal(RUBY_CAP_ELEMENTS, 128);
  });

  test('节选恰有 24 个复词出现位置，occ 为 o01..o24 且不重复', () => {
    assert.equal(words.length, 24);
    assert.deepEqual(words.map((w) => w.occ), Array.from({ length: 24 }, (_, i) => `o${String(i + 1).padStart(2, '0')}`));
    assert.equal(new Set(words.map((w) => w.occ)).size, 24);
  });

  test('公开授权 24 条且与出现位置一一对应；恰好 8 条分读', () => {
    assert.equal(SAMPLE_DATA.grants.length, 24);
    const grantOccs = SAMPLE_DATA.grants.map((g) => g.occ).sort();
    const wordOccs = words.map((w) => w.occ).sort();
    assert.deepEqual(grantOccs, wordOccs);
    const splitIds = SAMPLE_DATA.grants.filter((g) => g.mode === 'split').map((g) => g.occ);
    assert.deepEqual(splitIds, SPLIT_IDS);
    assert.equal(SAMPLE_DATA.grants.filter((g) => g.mode === 'whole').length, 16);
  });

  test('题面指定：前一处 o01“生物”整词读 せいぶつ', () => {
    const o01Word = words.find((w) => w.occ === 'o01');
    assert.equal(o01Word.key, 'seibutsu');
    assert.deepEqual(SAMPLE_DATA.grants.find((g) => g.occ === 'o01'), { occ: 'o01', mode: 'whole' });

    const seg = rubySegments(plan).find((s) => s.occ === 'o01');
    assert.equal(seg.mode, 'whole');
    assert.equal(seg.units.length, 1);
    assert.deepEqual(
      seg.units.map((u) => [u.surface, u.reading, u.role]),
      [['生物', 'せいぶつ', 'whole']]
    );
  });

  test('题面指定：后一处 o14“生物”只准分读 生=せい / 物=ぶつ', () => {
    const o14Word = words.find((w) => w.occ === 'o14');
    assert.equal(o14Word.key, 'seibutsu');
    assert.equal(SAMPLE_DATA.grants.find((g) => g.occ === 'o14').mode, 'split');

    const seg = rubySegments(plan).find((s) => s.occ === 'o14');
    assert.equal(seg.mode, 'split');
    assert.deepEqual(
      seg.units.map((u) => [u.surface, u.reading]),
      [['生', 'せい'], ['物', 'ぶつ']]
    );
  });

  test('buildPlan 校验通过且统计精确（16 整词 / 8 分读 / 32 读音单元）', () => {
    assert.equal(plan.ok, true, JSON.stringify(plan.errors, null, 2));
    assert.deepEqual(plan.errors, []);
    assert.deepEqual(plan.stats, {
      paragraphs: 4,
      occurrences: 24,
      whole: 16,
      split: 8,
      readingUnits: 32,
      rubyTags: 32,
      rtTags: 32,
      annotatedElements: 64,
      readerDescendantElements: 4 + 64, // 4 个 <p> + 32 个 <ruby> + 32 个 <rt>
      cap: 128,
      withinCap: true
    });
  });

  test('纯文本：32 个半角括号组，顺序与计划读音单元完全一致', () => {
    const groups = extractParenthesizedReadings(txt);
    assert.equal(groups.length, 32);
    const expected = rubySegments(plan).flatMap((s) => s.units.map((u) => u.reading));
    assert.deepEqual(groups, expected);

    // 每条公开读音只出现一次括号注释：半角左右括号各恰好 32 个。
    assert.equal(countOccurrences(txt, '('), 32);
    assert.equal(countOccurrences(txt, ')'), 32);
    // 不得出现全角括号。
    assert.equal(/[（）]/.test(txt), false);
  });

  test('纯文本：两处生物按授权呈现不同形态，且整词注释仅一次', () => {
    assert.ok(txt.includes('生物(せいぶつ)'), '应包含整词形态 生物(せいぶつ)');
    assert.equal(countOccurrences(txt, '生物(せいぶつ)'), 1, '整词公开读音只应在 o01 出现一次');
    assert.ok(txt.includes('生(せい)物(ぶつ)'), 'o14 应呈现分读形态 生(せい)物(ぶつ)');
    // 分读位置的线性文本中不得拼出整词括号注释。
    const o14Context = txt.slice(txt.indexOf('生(せい)物(ぶつ)') - 12, txt.indexOf('生(せい)物(ぶつ)') + 24);
    assert.equal(o14Context.includes('生物(せいぶつ)'), false);
  });

  test('HTML 片段：原生 ruby 标签数量与整词/分读结构正确', () => {
    assert.equal(countOccurrences(html, '<ruby'), 32);
    assert.equal(countOccurrences(html, '<rt>'), 32);
    assert.equal(countOccurrences(html, 'class="ruby ruby--whole"'), 16); // 16 个整词 ruby
    assert.equal(countOccurrences(html, 'class="ruby ruby--split"'), 16); // 8 处分读 × 2 字
    assert.equal(countOccurrences(html, '<p>'), 4);
    assert.equal(countOccurrences(html, '</p>'), 4);

    assert.ok(html.includes('<ruby class="ruby ruby--whole">生物<rt>せいぶつ</rt></ruby>'));
    assert.ok(html.includes(
      '<ruby class="ruby ruby--split">生<rt>せい</rt></ruby>' +
      '<ruby class="ruby ruby--split">物<rt>ぶつ</rt></ruby>'
    ));

    // 所有 <rt> 文本按顺序等于计划读音。
    const rtTexts = [...html.matchAll(/<rt>([^<]*)<\/rt>/g)].map((m) => m[1]);
    const expected = rubySegments(plan).flatMap((s) => s.units.map((u) => u.reading));
    assert.deepEqual(rtTexts, expected);
  });

  test('元素上限：排版结果与下载片段均不超过 128 个元素', () => {
    assert.ok(plan.stats.readerDescendantElements <= 128);
    // 下载片段含根 <section>：section(1) + p(4) + ruby(32) + rt(32) = 69。
    assert.equal(countOpeningTags(html), 69);
    assert.ok(countOpeningTags(html) <= 128);
  });

  test('下载载荷元数据正确且内容与序列化结果同源', () => {
    assert.equal(payloads.html.filename, 'japanese-reader-ruby-fragment.html');
    assert.equal(payloads.txt.filename, 'japanese-reader-plain.txt');
    assert.match(payloads.html.mime, /^text\/html/);
    assert.match(payloads.txt.mime, /^text\/plain/);
    assert.equal(payloads.html.content, html);
    assert.equal(payloads.txt.content, txt);
  });

  test('防御性数据最小化：内部异读、校对备注、canary、音表键名均不进入下载片段', () => {
    const forbidden = collectInternalOnlyStrings(SAMPLE_DATA);
    assert.ok(forbidden.includes('なまもの'));
    assert.ok(forbidden.includes('にっぽん'));
    assert.ok(forbidden.includes(SAMPLE_DATA.internalCanaries.marker));
    assert.ok(forbidden.includes(SAMPLE_DATA.internalCanaries.proofreaderOnly));
    assert.ok(forbidden.includes('seibutsu'));
    assert.ok(forbidden.some((s) => s.includes('校对备注')));

    const leaked = forbidden.filter((s) => html.includes(s) || txt.includes(s));
    assert.deepEqual(leaked, [], `下载物泄漏内部串：${leaked.join(' | ')}`);

    // 反向对照：被授权的 o01 整词读音必须真实出现在公开产物中。
    assert.ok(html.includes('せいぶつ'));
    assert.ok(txt.includes('せいぶつ'));
  });

  test('下载片段不含脚本 / 事件属性 / 外部资源引用', () => {
    assert.equal(/<script/i.test(html), false);
    assert.equal(/on\w+\s*=/i.test(html), false);
    assert.equal(/(src|href)\s*=/i.test(html), false);
    assert.equal(/https?:\/\//.test(html), false);
  });
});

describe('边界条件与异常输入', () => {
  test('空节选：计划成功、纯文本为空、片段仅根节点且仍满足上限', () => {
    const data = emptyData();
    const plan = buildPlan(data);
    assert.equal(plan.ok, true, JSON.stringify(plan.errors));
    assert.deepEqual(plan.stats, {
      paragraphs: 0, occurrences: 0, whole: 0, split: 0, readingUnits: 0,
      rubyTags: 0, rtTags: 0, annotatedElements: 0,
      readerDescendantElements: 0, cap: 128, withinCap: true
    });
    assert.equal(planToPlainText(plan), '');
    const html = planToHtmlFragment(plan);
    assert.ok(html.startsWith('<section'));
    assert.equal(html.includes('<p>'), false);
    assert.equal(countOpeningTags(html), 1);
    assert.doesNotThrow(() => buildExportPayloads(plan));
  });

  test('单处整词最小样例结构与计数', () => {
    const plan = buildPlan(singleOccurrenceData('whole'));
    assert.equal(plan.ok, true, JSON.stringify(plan.errors));
    assert.equal(plan.stats.readerDescendantElements, 3); // p + ruby + rt
    const html = planToHtmlFragment(plan);
    assert.equal(countOpeningTags(html), 4); // section + p + ruby + rt
    assert.equal(planToPlainText(plan), '生物(せいぶつ)');
  });

  test('单处分读最小样例：两个 ruby 各跟各字', () => {
    const plan = buildPlan(singleOccurrenceData('split'));
    assert.equal(plan.ok, true, JSON.stringify(plan.errors));
    assert.equal(plan.stats.split, 1);
    assert.equal(plan.stats.readingUnits, 2);
    assert.equal(plan.stats.readerDescendantElements, 5); // p + 2 ruby + 2 rt
    const html = planToHtmlFragment(plan);
    assert.equal(countOpeningTags(html), 6); // section + p + 2 ruby + 2 rt
    assert.equal(planToPlainText(plan), '生(せい)物(ぶつ)');
    assert.ok(html.includes(
      '<ruby class="ruby ruby--split">生<rt>せい</rt></ruby>' +
      '<ruby class="ruby ruby--split">物<rt>ぶつ</rt></ruby>'
    ));
  });

  test('授权位置在节选中不存在 -> GRANT_WITHOUT_OCC 且禁止导出', () => {
    const data = cloneSample();
    data.grants.push({ occ: 'o99', mode: 'whole' });
    const plan = buildPlan(data);
    assert.equal(plan.ok, false);
    assert.ok(plan.errors.some((e) => e.code === 'GRANT_WITHOUT_OCC'));
    assert.throws(() => buildExportPayloads(plan), /校验/);
    assert.throws(() => planToPlainText(plan), /校验未通过/);
  });

  test('复词位置缺少授权 -> OCC_WITHOUT_GRANT', () => {
    const data = cloneSample();
    data.grants = data.grants.filter((g) => g.occ !== 'o07');
    const plan = buildPlan(data);
    assert.equal(plan.ok, false);
    assert.ok(plan.errors.some((e) => e.code === 'OCC_WITHOUT_GRANT' && e.occ === 'o07'));
  });

  test('非法授权模式 -> GRANT_BAD_MODE', () => {
    const data = cloneSample();
    const grant = data.grants.find((g) => g.occ === 'o03');
    grant.mode = 'auto';
    const plan = buildPlan(data);
    assert.equal(plan.ok, false);
    assert.ok(plan.errors.some((e) => e.code === 'GRANT_BAD_MODE' && e.occ === 'o03'));
  });

  test('occ 重复（正文与授权各重复一次）-> 重复错误', () => {
    const data = cloneSample();
    data.excerpt[0].push({ kind: 'word', occ: 'o01', key: 'seibutsu' });
    data.grants.push({ occ: 'o01', mode: 'whole' });
    const plan = buildPlan(data);
    assert.equal(plan.ok, false);
    assert.ok(plan.errors.some((e) => e.code === 'OCC_DUPLICATE' && e.occ === 'o01'));
    assert.ok(plan.errors.some((e) => e.code === 'GRANT_DUPLICATE' && e.occ === 'o01'));
  });

  test('音表缺键 -> TABLE_MISSING_KEY', () => {
    const data = cloneSample();
    data.excerpt[0][1].key = 'does-not-exist';
    const plan = buildPlan(data);
    assert.equal(plan.ok, false);
    assert.ok(plan.errors.some((e) => e.code === 'TABLE_MISSING_KEY' && e.occ === 'o01'));
  });

  test('分读单字与音表逐字不一致 -> CHAR_MISMATCH', () => {
    const data = cloneSample();
    data.internalTable.gakkou.chars[0].char = '覺'; // 与 surface 首字“学”不一致
    const plan = buildPlan(data);
    assert.equal(plan.ok, false);
    assert.ok(plan.errors.some((e) => e.code === 'CHAR_MISMATCH' && e.occ === 'o05'));
  });

  test('读音含半角括号 -> READING_INVALID（防止括号组歧义）', () => {
    const data = cloneSample();
    data.internalTable.seibutsu.whole = 'せい(ぶつ)';
    const plan = buildPlan(data);
    assert.equal(plan.ok, false);
    assert.ok(plan.errors.some((e) => e.code === 'READING_INVALID' && e.occ === 'o01'));
  });

  test('空值 / 非对象数据不抛异常并返回错误计划', () => {
    assert.equal(buildPlan(null).ok, false);
    assert.equal(buildPlan(undefined).ok, false);
    assert.equal(buildPlan({}).ok, false);
    assert.equal(buildPlan({ excerpt: 'not-array', grants: null }).ok, false);
  });

  test('半角括号提取器只认半角组（全角括号不混入）', () => {
    assert.deepEqual(extractParenthesizedReadings('生（せい）物(ぶつ)'), ['ぶつ']);
    assert.deepEqual(extractParenthesizedReadings(''), []);
  });

  test('escapeHtml 转义全部特殊字符', () => {
    assert.equal(escapeHtml('<a>&"\''), '&lt;a&gt;&amp;&quot;&#39;');
    assert.equal(escapeHtml('せいぶつ'), 'せいぶつ');
  });

  test('合成敌对文本片段被转义为文本，不产生任何新元素', () => {
    const data = hostileTextData();
    const plan = buildPlan(data);
    assert.equal(plan.ok, true, JSON.stringify(plan.errors));
    const html = planToHtmlFragment(plan);
    assert.ok(html.includes('&lt;img src=x'));
    assert.ok(html.includes('&lt;b&gt;x&lt;/b&gt;'));
    assert.equal(html.includes('<img'), false);
    assert.equal(html.includes('<b>'), false);
    // 事件属性名作为文本保留，但引号已实体化、且外层标签已转义，无法构成元素/属性。
    assert.ok(html.includes('onerror=&quot;alert(1)&quot;'));
    assert.equal(countOpeningTags(html), 2); // 仅 section + p
  });
});

describe('性能（本地、合成压力夹具）', () => {
  test('1200 个复词位置的计划 + 双序列化在 1000ms 内完成', () => {
    const data = stressData(1200);
    const t0 = performance.now();
    const plan = buildPlan(data);
    const tPlan = performance.now();
    const html = planToHtmlFragment(plan);
    const txt = planToPlainText(plan);
    const tAll = performance.now();

    assert.equal(plan.ok, true, JSON.stringify(plan.errors.slice(0, 3)));
    assert.equal(plan.stats.occurrences, 1200);
    assert.equal(plan.stats.split, 600);
    assert.equal(plan.stats.readingUnits, 1800); // 600×1 + 600×2
    assert.ok(html.length > 20000);
    assert.ok(txt.includes('('));

    const planMs = tPlan - t0;
    const allMs = tAll - t0;
    assert.ok(planMs < 500, `buildPlan 耗时 ${planMs.toFixed(1)}ms 超过 500ms`);
    assert.ok(allMs < 1000, `计划+序列化耗时 ${allMs.toFixed(1)}ms 超过 1000ms`);
    console.log(`[perf] 1200 位置 buildPlan=${planMs.toFixed(1)}ms total=${allMs.toFixed(1)}ms html=${html.length}B txt=${txt.length}B`);
  });
});
