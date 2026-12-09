// 随题合成样例的“唯一事实源”（浏览器与 Node 测试共用，零 Node API）。
//
// 故事几何（全部为合成输入，仅 localhost 使用）：
//   - 甲单元 data/jia.js、乙单元 data/yi.js 各恰好 128 字节；
//   - 发布包 data/bundle.js 是【同一物理行】，按 atom 顺序拼接而成；
//   - 每个 atom 对应 SourceMap 中一个 segment 的起点：
//       kind='wrap'     → 1 字段 segment，显式标记“无原稿区间”（自动包装段）；
//       kind='original' → 4 字段 segment，落回 jia.js / yi.js 的指定行；
//   - 甲、乙来源的 segment 在同一生成行上交错出现，包装段夹在其间。
//
// 手写的 data/bundle.js.map 必须与 buildMappings() 的输出逐字符一致，
// test/fixtures.test.mjs 会强制校验这一点。

import { encodeSegment } from './vlq.js';

export const UNIT_BYTE_SIZE = 128;
export const GENERATED_FILE = 'bundle.js';
export const MAP_FILE = 'bundle.js.map';

/** 甲单元（jia.js）完整正文：7 个物理行，含结尾换行，UTF-8 恰好 128 字节。 */
export const JIA_SOURCE = `// JIA
function jia(n){
  if(n<0) throw Error('JIA_NEG');
  if(!n) throw Error('JIA_ZERO');
  return n+1;
}
// PAD 0123456789ab
`;

/** 乙单元（yi.js）完整正文：7 个物理行，含结尾换行，UTF-8 恰好 128 字节。 */
export const YI_SOURCE = `// YI
function yi(s){
  if(!s) throw Error('YI_EMPTY');
  if(s[0]==='x') throw Error('YI_X');
  return s;
}
// PAD abcdefghijkl
`;

export const UNITS = Object.freeze({
  jia: Object.freeze({
    unitId: 'jia',
    label: '甲单元',
    file: 'jia.js',
    source: JIA_SOURCE,
    // 关键错误行（1 基）
    errorLines: [3, 4],
    errorCodes: { 3: 'JIA_NEG', 4: 'JIA_ZERO' },
  }),
  yi: Object.freeze({
    unitId: 'yi',
    label: '乙单元',
    file: 'yi.js',
    source: YI_SOURCE,
    errorLines: [3, 4],
    errorCodes: { 3: 'YI_EMPTY', 4: 'YI_X' },
  }),
});

/** sources 数组顺序即 sourceIndex。 */
export const SOURCES = Object.freeze(['jia.js', 'yi.js']);
export const SOURCE_INDEX = Object.freeze({ 'jia.js': 0, 'yi.js': 1 });

/**
 * 生成行上的 atom 序列。text 必须与 data/bundle.js 的拼接结果逐字符一致。
 * 列号由 buildPlan() 按 text.length 累加得到（JS 字符串长度 = UTF-16 码元；
 * 本样例全部为 ASCII，与字节数、SourceMap 列约定一致）。
 */
export const ATOMS = Object.freeze([
  {
    id: 'w0-prefix-runtime',
    kind: 'wrap',
    text:
      "(function(global){'use strict';function __run(n,f,a){try{f(a);}catch(e){" +
      'global.__FEEDBACK_COLLECT__&&global.__FEEDBACK_COLLECT__(n,e.stack);}}',
    note: 'IIFE 自动包装前缀 + 场景运行器（无原稿）',
  },
  { id: 'w-jia-l3-open', kind: 'wrap', text: 'function jiaL3(n){', note: '甲 L3 片段的包装脚手架' },
  {
    id: 'j-l3',
    kind: 'original',
    source: 'jia.js',
    sourceLine: 3,
    sourceColumn: 0,
    text: "  if(n<0) throw Error('JIA_NEG');",
    note: '甲单元第 3 行原文（JIA_NEG 抛点）',
  },
  { id: 'w-jia-l3-close', kind: 'wrap', text: '}', note: '包装闭合' },
  { id: 'w-yi-l3-open', kind: 'wrap', text: 'function yiL3(s){', note: '乙 L3 片段的包装脚手架' },
  {
    id: 'y-l3',
    kind: 'original',
    source: 'yi.js',
    sourceLine: 3,
    sourceColumn: 0,
    text: "  if(!s) throw Error('YI_EMPTY');",
    note: '乙单元第 3 行原文（YI_EMPTY 抛点）',
  },
  { id: 'w-yi-l3-close', kind: 'wrap', text: '}', note: '包装闭合' },
  { id: 'w-jia-l4-open', kind: 'wrap', text: 'function jiaL4(n){', note: '甲 L4 片段的包装脚手架' },
  {
    id: 'j-l4',
    kind: 'original',
    source: 'jia.js',
    sourceLine: 4,
    sourceColumn: 0,
    text: "  if(!n) throw Error('JIA_ZERO');",
    note: '甲单元第 4 行原文（JIA_ZERO 抛点）',
  },
  { id: 'w-jia-l4-close', kind: 'wrap', text: '}', note: '包装闭合' },
  { id: 'w-yi-l4-open', kind: 'wrap', text: 'function yiL4(s){', note: '乙 L4 片段的包装脚手架' },
  {
    id: 'y-l4',
    kind: 'original',
    source: 'yi.js',
    sourceLine: 4,
    sourceColumn: 0,
    text: "  if(s[0]==='x') throw Error('YI_X');",
    note: '乙单元第 4 行原文（YI_X 抛点）',
  },
  { id: 'w-yi-l4-close', kind: 'wrap', text: '}', note: '包装闭合' },
  {
    id: 'w-guard-throw',
    kind: 'wrap',
    text: "function wrapGuard(){throw new Error('WRAP_GUARD');}",
    note: '包装段自身的守卫抛点（显式无原稿区间内）',
  },
  {
    id: 'w-runner-invoke',
    kind: 'wrap',
    text:
      "__run('jia-l3',jiaL3,-1);__run('jia-l4',jiaL4,0);" +
      "__run('yi-l3',yiL3,'');__run('yi-l4',yiL4,'xyz');" +
      "__run('wrap-guard',wrapGuard);})(globalThis);",
    note: '场景驱动与 IIFE 闭合（无原稿）',
  },
]);

/** 场景定义：真实执行时由 bundle 内 __run 捕获堆栈；column0 为抛点 0 基列。 */
export const SCENARIOS = Object.freeze([
  { name: 'jia-l3', collectorName: 'jia-l3', atomId: 'j-l3', throwColumn0: 170, expect: { status: 'original', source: 'jia.js', sourceLine: 3 } },
  { name: 'jia-l4', collectorName: 'jia-l4', atomId: 'j-l4', throwColumn0: 272, expect: { status: 'original', source: 'jia.js', sourceLine: 4 } },
  { name: 'yi-l3', collectorName: 'yi-l3', atomId: 'y-l3', throwColumn0: 220, expect: { status: 'original', source: 'yi.js', sourceLine: 3 } },
  { name: 'yi-l4', collectorName: 'yi-l4', atomId: 'y-l4', throwColumn0: 331, expect: { status: 'original', source: 'yi.js', sourceLine: 4 } },
  { name: 'wrap-guard', collectorName: 'wrap-guard', atomId: 'w-guard-throw', throwColumn0: 373, expect: { status: 'no-original', reason: 'one-field-segment' } },
]);

function byteLengthAsciiSafe(text) {
  // 样例正文全部 ASCII；保留 TextEncoder 以便将来加入非 ASCII 时仍正确。
  if (typeof TextEncoder !== 'undefined') {
    return new TextEncoder().encode(text).byteLength;
  }
  return Buffer.byteLength(text, 'utf8');
}

/** 计算完整计划：atom 绝对列、区间、mappings、map 对象、bundle 文本。 */
export function buildPlan() {
  let column = 0;
  const segments = ATOMS.map((atom) => {
    const segment = {
      id: atom.id,
      kind: atom.kind,
      generatedLine: 1,
      generatedColumn: column,
      textLength: atom.text.length,
      textEndExclusive: column + atom.text.length,
      source: atom.kind === 'original' ? atom.source : null,
      sourceIndex: atom.kind === 'original' ? SOURCE_INDEX[atom.source] : null,
      sourceLine: atom.kind === 'original' ? atom.sourceLine : null,
      sourceColumn: atom.kind === 'original' ? atom.sourceColumn : null,
      note: atom.note,
    };
    column += atom.text.length;
    return segment;
  });

  for (let i = 0; i < segments.length; i += 1) {
    segments[i].intervalEnd = i + 1 < segments.length ? segments[i + 1].generatedColumn : null;
  }

  const bundle = ATOMS.map((atom) => atom.text).join('');

  // 按 Source Map 相对增量编码 mappings（与 src/core/sourcemap.js 的状态机一致）。
  let prevGen = 0;
  let prevSrc = 0;
  let prevOrigLineZero = 0;
  let prevOrigCol = 0;
  const tokens = segments.map((seg) => {
    const fields = [seg.generatedColumn - prevGen];
    prevGen = seg.generatedColumn;
    if (seg.kind === 'wrap') {
      return encodeSegment(fields); // 1 字段 = 显式无原稿
    }
    fields.push(seg.sourceIndex - prevSrc);
    prevSrc = seg.sourceIndex;
    const origLineZero = seg.sourceLine - 1;
    fields.push(origLineZero - prevOrigLineZero);
    prevOrigLineZero = origLineZero;
    fields.push(seg.sourceColumn - prevOrigCol);
    prevOrigCol = seg.sourceColumn;
    return encodeSegment(fields);
  });
  const mappings = tokens.join(',');

  const sourceMap = {
    version: 3,
    file: GENERATED_FILE,
    sourceRoot: '',
    sources: [...SOURCES],
    names: [],
    mappings,
  };

  const noOriginalRanges = segments
    .filter((seg) => seg.kind === 'wrap')
    .map((seg) => ({
      segmentId: seg.id,
      generatedLine: 1,
      start: seg.generatedColumn,
      end: seg.intervalEnd,
      text: seg.intervalEnd === null
        ? `[${seg.generatedColumn},行尾)`
        : `[${seg.generatedColumn}, ${seg.intervalEnd})`,
    }));

  return {
    units: UNITS,
    segments,
    noOriginalRanges,
    bundle,
    bundleBytes: byteLengthAsciiSafe(bundle),
    mappings,
    sourceMap,
    manifest: {
      version: 1,
      note: '随题合成样例：单行交错发布包与显式无原稿区间；全部输入为合成数据。',
      generatedFile: GENERATED_FILE,
      mapFile: MAP_FILE,
      unitByteSize: UNIT_BYTE_SIZE,
      units: Object.values(UNITS).map((u) => ({
        unitId: u.unitId,
        label: u.label,
        file: u.file,
        bytes: byteLengthAsciiSafe(u.source),
        errorLines: u.errorLines,
        errorCodes: u.errorCodes,
      })),
      sources: SOURCES,
      segments: segments.map((s) => ({
        id: s.id,
        kind: s.kind,
        generatedLine: s.generatedLine,
        generatedColumn: s.generatedColumn,
        intervalEnd: s.intervalEnd,
        source: s.source,
        sourceLine: s.sourceLine,
        sourceColumn: s.sourceColumn,
      })),
      noOriginalRanges,
      scenarios: SCENARIOS.map((s) => ({ ...s })),
    },
  };
}

/** 便捷单例（纯计算，重复调用代价极小）。 */
let _plan = null;
export function plan() {
  if (!_plan) _plan = buildPlan();
  return _plan;
}
