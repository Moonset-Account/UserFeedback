// src/samples.js
// 随题合成的 MathML 样例与“ ground truth ”记录。
// 所有姓名、校勘备注、编号均为虚构，仅用于本地功能与边界验证；
// 不包含任何真实教材内容、凭据或外部数据。

import { escapeText, escapeAttr } from './xml-lite.js';

export const ENCODING = Object.freeze({
  typographic: 'text/x-synthetic-reading-typographic',
  plain: 'text/x-synthetic-reading-plain',
  internal: 'application/x-synthetic-internal-collation',
});

export const ROLE = Object.freeze({
  typographic: 'reading-typographic',
  plain: 'reading-plain',
  internal: 'internal-collation',
});

// 内部校勘备注中刻意放置的唯一“金丝雀”标记，用于泄露扫描。
export const INTERNAL_CANARY_PREFIX = 'CANARY-COLLATION-';
export const INTERNAL_MARKER_TOKENS = Object.freeze([
  '内部校勘备注',
  '内部校勘',
  '校勘备注',
  'INTERNAL-COLLATION',
  INTERNAL_CANARY_PREFIX,
  '仅供编辑核对',
]);

/** 确定性伪随机（LCG），保证测试可重复。 */
function lcg(seed) {
  let state = seed >>> 0;
  return () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return state / 0x100000000;
  };
}

export function typographicReading(num, den = 4) {
  return `${num}/${den}`;
}
export function plainReading(num, den = 4) {
  return `${num} of ${den}`;
}

/**
 * 构造一道分式的合成记录。
 * @param {object} p
 * @param {number|string} p.num 分子（题面域为 1|2|3；边界样例可传字符串）
 * @param {number|string} [p.den=4] 分母
 * @param {number} p.seq 0 基序号
 * @param {number} [p.seed]
 * @param {string} [p.typ] 覆盖排版读法原文
 * @param {string} [p.plain] 覆盖纯文本读法原文
 * @param {string} [p.note] 覆盖内部备注原文
 */
export function makeRecord({ num, den = 4, seq, seed = 20261209, typ, plain, note }) {
  const canary = `${INTERNAL_CANARY_PREFIX}${seed}-${String(seq + 1).padStart(3, '0')}`;
  return {
    id: `f${String(seq + 1).padStart(3, '0')}`,
    seq,
    num,
    den,
    typ: typ ?? typographicReading(num, den),
    plain: plain ?? plainReading(num, den),
    note: note ?? [
      `【内部校勘备注 ${canary}】第 ${seq + 1} 式：底本分子作 ${num}，`,
      `校录以通行本为准；分母 ${den} 各本一致。此条仅供编辑核对，不得进入公开节选。`,
    ].join(''),
    canary,
  };
}

/**
 * 生成 n 道混排分式记录。
 * 前三道强制为 1、2、3，保证三种分子都出现；其余由确定性 LCG 在 1..3 中选取。
 */
export function makeMixedRecords(count, { seed = 20261209 } = {}) {
  const rand = lcg(seed + count);
  const records = [];
  for (let seq = 0; seq < count; seq += 1) {
    let num;
    if (seq === 0) num = 1;
    else if (seq === 1) num = 2;
    else if (seq === 2) num = 3;
    else num = 1 + Math.floor(rand() * 3);
    records.push(makeRecord({ num, seq, seed }));
  }
  return records;
}

/** 全部同一分子的边界记录（去重后应只剩 1 份替代说明）。 */
export function makeSameNumeratorRecords(count, num = 2, { seed = 20261209 } = {}) {
  return Array.from({ length: count }, (_, seq) => makeRecord({ num, seq, seed }));
}

function annotationXml(encoding, role, content) {
  return [
    `        <annotation encoding="${encoding}" data-role="${role}">`,
    `          ${escapeText(content)}`,
    `        </annotation>`,
  ].join('\n');
}

/** 把一条记录序列化为带多份注释的 MathML <math> 片段。 */
export function recordToMathXml(rec, { order = ['mfrac', 'typ', 'plain', 'internal'] } = {}) {
  const pieces = {
    mfrac: [
      '        <mfrac>',
      `          <mn>${escapeText(rec.num)}</mn>`,
      `          <mn>${escapeText(rec.den)}</mn>`,
      '        </mfrac>',
    ].join('\n'),
    typ: annotationXml(ENCODING.typographic, ROLE.typographic, rec.typ),
    plain: annotationXml(ENCODING.plain, ROLE.plain, rec.plain),
    internal: annotationXml(ENCODING.internal, ROLE.internal, rec.note),
  };
  const inner = order.map((key) => pieces[key]).join('\n');
  return [
    `      <math data-formula-id="${rec.id}" data-seq="${rec.seq}">`,
    '        <semantics>',
    inner,
    '        </semantics>',
    '      </math>',
  ].join('\n');
}

/** 把记录列表包装成完整的合成教材源文档（XML）。 */
export function buildSourceXml(records, { sampleId = 'synthetic', title = '合成教材样例' } = {}) {
  const maths = records.map((rec) => recordToMathXml(rec)).join('\n');
  return [
    '<?xml version="1.0" encoding="UTF-8"?>',
    '<!-- 随题合成数据：仅用于本地功能与边界验证，非真实教材内容。 -->',
    `<textbook-source xmlns="https://example.invalid/synthetic-textbook"`,
    `                 data-sample-id="${escapeAttr(sampleId)}" data-title="${escapeAttr(title)}">`,
    '  <section data-section="fractions">',
    maths,
    '  </section>',
    '</textbook-source>',
    '',
  ].join('\n');
}

/**
 * 题面回归扰动：调换“首次出现的分子”和“读法”。
 *
 * 这里实现为最直接的值槽位交换：第一式 mfrac 的分子文本 与其排版读法
 * 注释原文互换（分子槽得到读法字符串，读法注释得到原分子值）。
 * 交换后第一式的“渲染分子”和“该式自带读法”故意不一致，
 * 用于验证转换器始终按“每式自己的注释”关联说明，而不是用分子套模板或按序号猜 ID。
 */
export function makeSwapFirstSample() {
  const base = makeMixedRecords(24, { seed: 49668 });
  const first = base[0];
  const swappedFirst = makeRecord({
    num: first.typ,          // 分子槽 <- 原排版读法原文 '1/4'
    den: first.den,
    seq: 0,
    seed: 49668,
    typ: String(first.num),   // 排版读法槽 <- 原分子值 '1'
    plain: first.plain,
    note: first.note,
  });
  const records = [swappedFirst, ...base.slice(1)];
  return {
    id: 'swap-first-value',
    label: '调换首式分子与读法（值槽互换）',
    records,
    xml: buildSourceXml(records, { sampleId: 'swap-first-value', title: '调换首式回归样例' }),
    // 交换后第一式在 typographic 模式下的所选读法就是 '1'。
    swap: { index: 0, originalNum: 1, originalTyp: '1/4', afterNum: '1/4', afterTyp: '1' },
  };
}

/**
 * 另一种调换扰动：交换首式的“读法注释位置”（注释移到 mfrac 之前，且注释顺序打乱），
 * 验证基于 encoding/role 的内容关联不依赖文档顺序。
 */
export function makeSwapOrderSample() {
  const records = makeMixedRecords(24, { seed: 49668 });
  const first = records[0];
  const xml = buildSourceXml(records, { sampleId: 'swap-order', title: '注释顺序打乱样例' })
    // 仅重排第一式：把它整体替换为 order 已打乱的版本。
    .replace(
      recordToMathXml(first),
      recordToMathXml(first, { order: ['internal', 'plain', 'typ', 'mfrac'] }),
    );
  return {
    id: 'swap-order',
    label: '首式注释与分式位置调换（顺序无关）',
    records,
    xml,
    swap: { index: 0, note: '首式内部/纯文本/排版注释与 mfrac 的顺序被整体打乱' },
  };
}

/**
 * 跨式交换首式与第二式的排版读法原文（分子不动）。
 * 去重后的说明集合仍只有 {1/4,2/4,3/4} 三份，但每式必须指回自己注释对应的说明。
 */
export function makeCrossReadingSwapSample() {
  const records = makeMixedRecords(24, { seed: 49668 });
  const [a, b] = records;
  const swappedA = makeRecord({ ...a, typ: b.typ, note: a.note });
  const swappedB = makeRecord({ ...b, typ: a.typ, note: b.note });
  const next = [swappedA, swappedB, ...records.slice(2)];
  return {
    id: 'cross-reading-swap',
    label: '首两式读法互换（跨式关联回归）',
    records: next,
    xml: buildSourceXml(next, { sampleId: 'cross-reading-swap', title: '跨式读法互换样例' }),
    swap: { index: 0, from: a.id, to: b.id, typA: b.typ, typB: a.typ },
  };
}

/** 单式边界样例。 */
export function makeSingleSample() {
  const records = [makeRecord({ num: 3, seq: 0, seed: 7 })];
  return {
    id: 'single',
    label: '边界：仅 1 道分式',
    records,
    xml: buildSourceXml(records, { sampleId: 'single', title: '单式边界样例' }),
  };
}

/** 37 道全部分子为 2 的边界样例（替代说明应去重为 1 份）。 */
export function makeAllSame37Sample() {
  const records = makeSameNumeratorRecords(37, 2, { seed: 37 });
  return {
    id: 'same-37',
    label: '边界：37 道同分子（均为 2）',
    records,
    xml: buildSourceXml(records, { sampleId: 'same-37', title: '37 道同分子边界样例' }),
  };
}

/** 24 道混排主样例（题面明确点名）。 */
export function makeMixed24Sample() {
  const records = makeMixedRecords(24, { seed: 20261209 });
  return {
    id: 'mixed-24',
    label: '24 道分式混排（1/2/3，分母 4）',
    records,
    xml: buildSourceXml(records, { sampleId: 'mixed-24', title: '24 道混排合成样例' }),
    capDescriptions: 3,
  };
}

/** 37 道混排主样例（题面明确点名）。 */
export function makeMixed37Sample() {
  const records = makeMixedRecords(37, { seed: 20261209 });
  return {
    id: 'mixed-37',
    label: '37 道分式混排（1/2/3，分母 4）',
    records,
    xml: buildSourceXml(records, { sampleId: 'mixed-37', title: '37 道混排合成样例' }),
    capDescriptions: 3,
  };
}

/** 供 UI / 测试统一取用的全部样例。 */
export function allSamples() {
  return [
    makeMixed24Sample(),
    makeMixed37Sample(),
    makeSwapFirstSample(),
    makeSwapOrderSample(),
    makeCrossReadingSwapSample(),
    makeSingleSample(),
    makeAllSame37Sample(),
  ];
}
