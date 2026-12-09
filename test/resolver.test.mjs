import { test } from 'node:test';
import assert from 'node:assert/strict';
import { resolveFrame, buggyBorrowLookup, parseStackFrames } from '../src/core/resolver.js';
import { loadShippedSourceMap } from './helpers.mjs';

/**
 * 边界列矩阵：[列, 期望状态, 期望 source:line 或 null]
 * 列全部是 SourceMap 约定的 0 基生成列；覆盖每个区间的起点、内部、末列、
 * 以及“下一段起点”的边界。
 */
const COLUMN_CASES = [
  // A0 w0 [0,142)
  [0, 'no-original', null],
  [1, 'no-original', null],
  [141, 'no-original', null],
  // A1 w-jia-l3-open [142,160)
  [142, 'no-original', null],
  [159, 'no-original', null],
  // A2 jia.js:3 [160,193)
  [160, 'original', 'jia.js:3'],
  [170, 'original', 'jia.js:3'], // JIA_NEG throw 关键字列
  [176, 'original', 'jia.js:3'], // Error( 调用列附近（真实堆栈落点）
  [192, 'original', 'jia.js:3'], // 区间最后一列（分号）
  // A3 包装闭合 [193,194)
  [193, 'no-original', null],
  // A4 yiL3 open [194,211)
  [194, 'no-original', null],
  [210, 'no-original', null],
  // A5 yi.js:3 [211,244)
  [211, 'original', 'yi.js:3'],
  [220, 'original', 'yi.js:3'],
  [243, 'original', 'yi.js:3'],
  // A6 [244,245) / A7 [245,263)
  [244, 'no-original', null],
  [245, 'no-original', null],
  [262, 'no-original', null],
  // A8 jia.js:4 [263,296)
  [263, 'original', 'jia.js:4'],
  [272, 'original', 'jia.js:4'],
  [295, 'original', 'jia.js:4'],
  // A9 [296,297) / A10 [297,314)
  [296, 'no-original', null],
  [297, 'no-original', null],
  [313, 'no-original', null],
  // A11 yi.js:4 [314,351)
  [314, 'original', 'yi.js:4'],
  [331, 'original', 'yi.js:4'],
  [350, 'original', 'yi.js:4'],
  // A12 [351,352)
  [351, 'no-original', null],
  // A13 wrapGuard [352,404)
  [352, 'no-original', null],
  [373, 'no-original', null], // throw 关键字列
  [383, 'no-original', null], // Error 调用列附近
  [403, 'no-original', null],
  // A14 runner [404, 行尾/∞)
  [404, 'no-original', null],
  [546, 'no-original', null], // bundle 最后一个字符
  [9999, 'no-original', null], // 超出末尾仍由最后一段（包装）覆盖
];

test('正确解析器：全部正常与边界列落回正确单元行或显式无原稿', async () => {
  const sm = await loadShippedSourceMap();
  for (const [column, expectStatus, expectLocation] of COLUMN_CASES) {
    const r = resolveFrame(sm, 1, column);
    assert.equal(r.status, expectStatus, `col=${column} status（实际 ${r.status}）`);
    if (expectStatus === 'original') {
      assert.equal(`${r.source}:${r.sourceLine}`, expectLocation, `col=${column} 归因`);
    } else {
      assert.equal(r.source, null, `col=${column} 不得带 source`);
      assert.equal(r.sourceLine, null, `col=${column} 不得带行号`);
    }
  }
});

test('边界语义：恰好等于下一段起点时归新段，前一列归旧段', async () => {
  const sm = await loadShippedSourceMap();
  assert.equal(resolveFrame(sm, 1, 159).status, 'no-original');
  assert.equal(resolveFrame(sm, 1, 160).sourceLine, 3);
  assert.equal(resolveFrame(sm, 1, 192).source, 'jia.js');
  assert.equal(resolveFrame(sm, 1, 193).status, 'no-original');
  assert.equal(resolveFrame(sm, 1, 210).status, 'no-original');
  assert.equal(resolveFrame(sm, 1, 211).source, 'yi.js');
  assert.equal(resolveFrame(sm, 1, 350).sourceLine, 4);
  assert.equal(resolveFrame(sm, 1, 351).status, 'no-original');
  assert.equal(resolveFrame(sm, 1, 403).status, 'no-original');
  assert.equal(resolveFrame(sm, 1, 404).status, 'no-original');
});

test('回归对照：旧的“跳过无原稿段、借前一条业务位置”逻辑在包装区间出错', async () => {
  const sm = await loadShippedSourceMap();

  // 包装段 A3（夹在甲 L3 与乙 L3 之间）：旧逻辑借用甲 L3
  let correct = resolveFrame(sm, 1, 193);
  let buggy = buggyBorrowLookup(sm, 1, 193);
  assert.equal(correct.status, 'no-original');
  assert.equal(buggy.status, 'borrowed-original');
  assert.equal(`${buggy.source}:${buggy.sourceLine}`, 'jia.js:3');
  assert.equal(buggy.borrowedSegmentColumn, 160);

  // 包装段 A6/A7（乙 L3 区间之后、甲 L4 之前）：旧逻辑借最近的前一条业务段 = 乙 L3@211
  buggy = buggyBorrowLookup(sm, 1, 245);
  assert.equal(`${buggy.source}:${buggy.sourceLine}`, 'yi.js:3');
  assert.equal(buggy.borrowedSegmentColumn, 211);

  // 包装段 A3（甲 L3@160 之后、乙 L3 起点 194 之前）：旧逻辑借甲 L3
  buggy = buggyBorrowLookup(sm, 1, 194);
  assert.equal(`${buggy.source}:${buggy.sourceLine}`, 'jia.js:3');
  assert.equal(buggy.borrowedSegmentColumn, 160);

  // 守卫包装段 A13（在乙 L4 之后）：旧逻辑借用乙 L4 —— 印证“有时借用前一条业务语句”
  correct = resolveFrame(sm, 1, 373);
  buggy = buggyBorrowLookup(sm, 1, 373);
  assert.equal(correct.status, 'no-original');
  assert.equal(`${buggy.source}:${buggy.sourceLine}`, 'yi.js:4');
  assert.equal(buggy.borrowedSegmentColumn, 314);

  // 运行器尾段：旧逻辑同样借乙 L4
  buggy = buggyBorrowLookup(sm, 1, 404);
  assert.equal(`${buggy.source}:${buggy.sourceLine}`, 'yi.js:4');

  // 真正的业务列上，新旧逻辑一致（都落回对应行）
  for (const [col, loc] of [[170, 'jia.js:3'], [220, 'yi.js:3'], [272, 'jia.js:4'], [331, 'yi.js:4']]) {
    const r = resolveFrame(sm, 1, col);
    const b = buggyBorrowLookup(sm, 1, col);
    assert.equal(`${r.source}:${r.sourceLine}`, loc);
    assert.equal(`${b.source}:${b.sourceLine}`, loc);
  }
});

test('parseStackFrames：解析 V8 风格堆栈并做 1基→0基 换算', () => {
  const stack = [
    "Error: JIA_NEG",
    '    at jiaL3 (bundle.js:1:177)',
    '    at __run (bundle.js:1:28)',
    '    at bundle.js:1:404',
  ].join('\n');
  const frames = parseStackFrames(stack, 'bundle.js');
  assert.equal(frames.length, 3);
  assert.deepEqual(
    frames.map((f) => [f.fn, f.line, f.rawColumn, f.column]),
    [
      ['jiaL3', 1, 177, 176],
      ['__run', 1, 28, 27],
      [null, 1, 404, 403],
    ],
  );
  assert.deepEqual(parseStackFrames('no frames here', 'bundle.js'), []);
});

test('非法列/行参数防御', async () => {
  const sm = await loadShippedSourceMap();
  assert.throws(() => resolveFrame(sm, 0, 10), /generatedLine/);
  assert.throws(() => resolveFrame(sm, 1, -1), /generatedColumn/);
  assert.throws(() => resolveFrame(sm, 1.5, 10), /generatedLine/);
});
