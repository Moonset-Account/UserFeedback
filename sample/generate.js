/*
 * 生成合成样例 sample/public-record.txt（纯本地、确定性、无依赖）。
 *
 * 样例性质（对应题面）：
 *  - 24 至 37 行的定宽记录；
 *  - 含制表符（制表位每 4 列），且对每个合法起点 2..5，都存在某行的窗口
 *    起点或终点落在制表符展开空白的中间；
 *  - 含字面 < 和 &（以及不需要转义的 >）；
 *  - 多数行带靠右的内部尾注（统一右对齐到第 40 列结束，标记为 ;;NOTE-nn），
 *    尾注全部位于任何合法窗口（最远到第 9 列）之外，不得被外发。
 *
 * 用法：node sample/generate.js
 * 被 require 时只导出 buildSample()，不写文件（供测试做逐字节一致性核验）。
 */
'use strict';

const X = require('../src/exporter.js');

const NOTE_END_COL = 40; // 尾注右对齐：每行展开后尾注在第 40 列结束

// 各行正文（制表符用 \t 表示）。空串表示空行。
const CONTENTS = [
  '\tA<',          // 制表符在第 0 列，展开占 0-3 列：起点 2 从空白中间开始
  'ABCD\tE&',      // 制表符在第 4 列，展开占 4-7 列：起点 5 从空白中间开始
  'ABCDEFGH\tI<',  // 制表符在第 8 列，展开占 8-11 列：起点 5 的窗口终点落在空白中间
  'X\tY2<',
  'Z88\t<&',
  'Q\t\tK',
  'J5\t\t&',
  'ABCDE\tF',
  'GHIJKL\tM<',
  'N&O\tP<Q',
  'R<S&T\tU',
  'VW\tX&Y<Z',
  'A',             // 短行：展开后不足窗口，需补空格
  '',              // 空行
  '   x',          // 前导空白行：窗口起点落在行首空白中
  'B2\t\t\tC',
  'C3<D\tE&F',
  'D4\tG>H',       // 字面 > 不需要转义
  'E&\tI',
  'F5\tJ<K\tL',
  'G6\t\tM&',
  'H7<N\tO',
  'I8\tP&Q<R',
  'J9\t\t\tS<',
  'K&\tT',
  'L1<U\tV',
  'M2\tW&X',
  'N3\t\tY<Z',
  'O&P\tQ',
  'R4\tS<T\tU&',
  'S5\tV',
  'T6&W\tX<Y',
];

// 不带尾注的行（正文索引）
const NO_NOTE = new Set([12, 13, 14]);

function noteFor(i) {
  let note = ';;NOTE-' + String(i + 1).padStart(2, '0');
  if (i % 5 === 0) note += '<&'; // 部分尾注也含特殊字符，验证其不会泄漏
  return note;
}

function buildLine(content, i) {
  if (NO_NOTE.has(i)) return content;
  const note = noteFor(i);
  const width = Array.from(X.expandTabs(content)).length;
  const pad = NOTE_END_COL - note.length - width;
  if (pad < 1) throw new Error('第 ' + (i + 1) + ' 行正文过宽，无法右对齐尾注');
  return content + ' '.repeat(pad) + note;
}

function buildSample() {
  return CONTENTS.map(buildLine).join('\n') + '\n';
}

if (require.main === module) {
  const fs = require('fs');
  const path = require('path');
  const text = buildSample();
  const outPath = path.join(__dirname, 'public-record.txt');
  fs.writeFileSync(outPath, text, 'utf8');
  console.log('已生成 ' + outPath + '（' + CONTENTS.length + ' 行，' + X.byteLength(text) + ' 字节）');
}

module.exports = { buildSample, CONTENTS, NOTE_END_COL, NO_NOTE };
