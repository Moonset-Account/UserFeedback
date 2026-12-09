/*
 * 测试套件（纯本地、无依赖）：node tests/run-tests.js
 *
 * 覆盖：
 *  A. 制表符展开（制表位每 4 列）
 *  B. 起点列校验（仅 2..5）
 *  C. 窗口裁剪（恰好 5 列、补空格、窗口落在制表符空白中间）
 *  D. 必要 HTML 转义（& 与 <，> 不转义）
 *  E. 合成样例核验（行数 24–37、尾注右对齐、逐起点外发、字节预算、
 *     尾注不泄漏、逐行与独立实现一致、空行/短行/前导空白行）
 *  F. 字节预算语义（精确等于 pre 标签 + 转义文字 + 行间换行）
 *  G. 性能（20 万行合成输入）
 *  H. 数据最小化与防御性检查（无网络访问、只外发窗口内容）
 *  I. 换行处理（CRLF、末尾换行、中间空行）
 */
'use strict';

const fs = require('fs');
const path = require('path');
const X = require('../src/exporter.js');
const { buildSample, NOTE_END_COL } = require('../sample/generate.js');

const ROOT = path.join(__dirname, '..');
let passed = 0;
let failed = 0;

function ok(cond, name, extra) {
  if (cond) { passed++; console.log('  PASS ' + name); }
  else {
    failed++;
    console.log('  FAIL ' + name + (extra !== undefined ? '  -- ' + extra : ''));
  }
}
function eq(actual, expected, name) {
  ok(actual === expected, name,
    '期望 ' + JSON.stringify(expected) + '，实际 ' + JSON.stringify(actual));
}
function section(title) { console.log('\n[' + title + ']'); }

// 独立重实现（与 src/exporter.js 写法不同），用于交叉核验，避免同源错误。
function expand2(line) {
  let out = '';
  let col = 0;
  for (const ch of line) {
    if (ch === '\t') {
      const n = 4 - (col % 4);
      out = out.padEnd(out.length + n, ' ');
      col += n;
    } else {
      out += ch;
      col += 1;
    }
  }
  return out;
}
function window2(line, start) {
  const e = Array.from(expand2(line));
  const w = e.slice(start, start + 5);
  while (w.length < 5) w.push(' ');
  return w.join('');
}

/* ---------- A. 制表符展开 ---------- */
section('A. 制表符展开');
eq(X.expandTabs('a\tb'), 'a   b', 'tab 在第 1 列补 3 空格');
eq(X.expandTabs('\t'), '    ', 'tab 在第 0 列补 4 空格');
eq(X.expandTabs('ab\tcd'), 'ab  cd', 'tab 在第 2 列补 2 空格');
eq(X.expandTabs('abc\t'), 'abc ', 'tab 在第 3 列补 1 空格');
eq(X.expandTabs('abcd\te'), 'abcd    e', 'tab 在第 4 列补 4 空格');
eq(X.expandTabs('no-tab'), 'no-tab', '无 tab 原样返回');
eq(X.expandTabs(''), '', '空串展开为空串');
eq(X.expandTabs('\t\t'), '        ', '连续两个 tab');

/* ---------- B. 起点列校验 ---------- */
section('B. 起点列校验');
for (const bad of [1, 6, 0, 2.5, -1, '3', NaN, undefined]) {
  let threw = false;
  try { X.validateStart(bad); } catch (e) { threw = e instanceof RangeError; }
  ok(threw, '拒绝起点 ' + JSON.stringify(bad));
}
for (const good of [2, 3, 4, 5]) {
  let threw = false;
  try { X.validateStart(good); } catch (e) { threw = true; }
  ok(!threw, '接受起点 ' + good);
}
{
  let threw = false;
  try { X.exportRecord('abc', 1); } catch (e) { threw = true; }
  ok(threw, 'exportRecord 拒绝非法起点');
}

/* ---------- C. 窗口裁剪 ---------- */
section('C. 窗口裁剪');
eq(X.sliceWindow('ABCDEFGH', 2), 'CDEFG', '常规裁剪 2..6');
eq(X.sliceWindow('ABCDEFGH', 5), 'FGH  ', '行尾不足补空格');
eq(X.sliceWindow('', 3), '     ', '空行补 5 空格');
eq(X.sliceWindow('A', 2), '     ', '短行补 5 空格');
eq(X.sliceWindow('    A<', 2), '  A< ', '窗口起点在制表符空白中间（\\tA< 展开后）');
eq(X.sliceWindow('ABCD    E&', 2), 'CD   ', '窗口终点在制表符空白中间');
eq(X.sliceWindow('ABCD    E&', 5), '   E&', '窗口起点在制表符空白中间（起点 5）');
eq(X.sliceWindow('ABCDEFGH    I<', 5), 'FGH  ', '起点 5 窗口终点落在 8-11 列 tab 空白中');

/* ---------- D. 必要 HTML 转义 ---------- */
section('D. 必要 HTML 转义');
eq(X.escapeHtml('a<&>b'), 'a&lt;&amp;>b', '& 与 < 转义，> 不转义');
eq(X.escapeHtml(''), '', '空串转义为空串');
eq(X.escapeHtml('  '), '  ', '空白不转义');
eq(X.unescapeHtml(X.escapeHtml('<&> &amp; <')), '<&> &amp; <', '转义/反转义往返一致');

/* ---------- E. 合成样例核验 ---------- */
section('E. 合成样例核验');
const samplePath = path.join(ROOT, 'sample', 'public-record.txt');
const sample = fs.readFileSync(samplePath, 'utf8');
eq(sample, buildSample(), '样例文件与生成器输出逐字节一致（可 node sample/generate.js 再生成）');

const sampleLines = X.splitLines(sample);
ok(sampleLines.length >= 24 && sampleLines.length <= 37,
  '样例行数在 24..37，实际 ' + sampleLines.length);
ok(sample.includes('\t'), '样例含制表符');
ok(sample.includes('<') && sample.includes('&'), '样例含字面 < 和 &');
ok(sample.includes(';;NOTE-'), '样例含内部尾注标记');

{
  let aligned = true;
  for (const line of sampleLines) {
    if (line.includes(';;NOTE')) {
      const w = Array.from(X.expandTabs(line)).length;
      if (w !== NOTE_END_COL) aligned = false;
    }
  }
  ok(aligned, '所有尾注右对齐：展开后行宽恰为 ' + NOTE_END_COL + ' 列');
}

{
  // 制表位每 4 列：tab 展开区间总是 [4k+m, 4k+4)，其最后一列必为 4k+3。
  // 因此“窗口从/到 tab 空白中间”只对起点 2、5（及其终点 6、9）可能发生；
  // 起点 3、4 的窗口边界必然落在 tab 空白边界上。分别核验：
  const strictlyInside = (line, col) =>
    X.tabSpans(line).some(([a, b]) => a < col && col < b - 1);
  const intersects = (line, lo, hi) =>
    X.tabSpans(line).some(([a, b]) => a < hi && lo < b);

  ok(sampleLines.some((l) => strictlyInside(l, 2)),
    '起点 2：存在窗口起点落在 tab 空白中间的行');
  ok(sampleLines.some((l) => strictlyInside(l, 6)),
    '起点 2：存在窗口终点（第 6 列）落在 tab 空白中间的行');
  ok(sampleLines.some((l) => strictlyInside(l, 5)),
    '起点 5：存在窗口起点落在 tab 空白中间的行');
  ok(sampleLines.some((l) => strictlyInside(l, 9)),
    '起点 5：存在窗口终点（第 9 列）落在 tab 空白中间的行');
  ok(sampleLines.some((l) => intersects(l, 3, 8)),
    '起点 3：存在窗口与 tab 空白相交的行（边界情形）');
  ok(sampleLines.some((l) => intersects(l, 4, 9)),
    '起点 4：存在窗口与 tab 空白相交的行（边界情形）');
}

for (let start = 2; start <= 5; start++) {
  const r = X.exportRecord(sample, start);
  eq(r.lineCount, sampleLines.length, '起点 ' + start + '：行数一致');
  ok(r.windows.every((w) => Array.from(w).length === 5),
    '起点 ' + start + '：每行窗口恰好 5 列');
  ok(r.html.startsWith('<pre>') && r.html.endsWith('</pre>'),
    '起点 ' + start + '：恰由一对 pre 标签包裹');
  eq(r.bytes, r.budget, '起点 ' + start + '：字节数等于预算（无多余字节）');
  ok(r.bytes <= r.budget, '起点 ' + start + '：字节数不超过预算');

  const body = r.html.slice('<pre>'.length, -'</pre>'.length);
  ok(!body.includes('<'), '起点 ' + start + '：正文无未转义的 <');
  ok(!body.replace(/&lt;|&amp;/g, '').includes('&'),
    '起点 ' + start + '：正文无未转义的 &');
  ok(!r.html.includes(';;NOTE'), '起点 ' + start + '：尾注未泄漏（;;NOTE 不出现）');
  ok(!r.html.includes('NOTE'), '起点 ' + start + '：尾注未泄漏（NOTE 不出现）');

  const roundTrip = body.split('\n').map(X.unescapeHtml);
  eq(JSON.stringify(roundTrip), JSON.stringify(r.windows),
    '起点 ' + start + '：去掉 pre、按行反转义后逐行等于窗口');

  const cross = sampleLines.map((l) => window2(l, start));
  eq(JSON.stringify(r.windows), JSON.stringify(cross),
    '起点 ' + start + '：与独立实现逐行一致（展开后裁窗）');
}

{
  const r2 = X.exportRecord(sample, 2);
  ok(r2.windows.some((w) => w.startsWith(' ')), '存在以空白开头的窗口（左端空白保留）');
  ok(r2.windows.some((w) => w.endsWith(' ')), '存在以空白结尾的窗口（右端空白保留）');
  eq(r2.windows[13], '     ', '空行外发为 5 个空格');
  eq(r2.windows[12], '     ', '短行（A）外发为 5 个空格');
  eq(r2.windows[14], ' x   ', '前导空白行（"   x"）起点 2 裁出 " x   "');
  eq(r2.windows[0], '  A< ', '首行（\\tA<）起点 2 从 tab 空白中间裁出 "  A< "');
}

/* ---------- F. 字节预算语义 ---------- */
section('F. 字节预算语义');
{
  const r = X.exportRecord('  ab\n  <&', 2); // 两行，内容在第 2-3 列，窗口恰为 'ab   ' 与 '<&   '
  const expected = '<pre>ab   \n&lt;&amp;   </pre>'; // 第二行转义后为 '&lt;&amp;   '
  eq(r.html, expected, 'HTML 精确等于 pre + 转义文字 + 行间换行');
  eq(r.bytes, X.byteLength(expected), '字节数按 UTF-8 计');
  eq(r.budget, 5 + 6 + 5 + 1 + 12, '预算 = <pre> + </pre> + 行1(5) + 换行(1) + 行2转义后(12)');
  ok(!r.html.endsWith('</pre>\n'), '文件末尾无多余换行');
}

/* ---------- G. 性能 ---------- */
section('G. 性能');
{
  const n = 200000;
  const big = Array.from({ length: n }, (_, i) =>
    'ID' + (i % 97) + '\tVAL<' + (i % 10) + '&\t\t\t\t;;NOTE-x').join('\n');
  const t0 = process.hrtime.bigint();
  const r = X.exportRecord(big, 3);
  const ms = Number(process.hrtime.bigint() - t0) / 1e6;
  eq(r.lineCount, n, '20 万行全部处理');
  ok(r.windows.every((w) => w.length === 5), '20 万行窗口均为 5 列');
  ok(r.bytes <= r.budget, '20 万行仍满足字节预算');
  ok(ms < 3000, '20 万行导出耗时 ' + ms.toFixed(1) + ' ms（< 3000 ms）');
}

/* ---------- H. 数据最小化与防御性检查 ---------- */
section('H. 数据最小化与防御性检查');
{
  const indexHtml = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
  ok(!/https?:\/\//.test(indexHtml), 'index.html 无任何外部 URL');
  ok(!indexHtml.includes('XMLHttpRequest'), 'index.html 不使用 XHR');
  ok(!/fetch\(\s*['"]https?:/.test(indexHtml), 'index.html 不 fetch 外部地址');

  const exporterSrc = fs.readFileSync(path.join(ROOT, 'src', 'exporter.js'), 'utf8');
  ok(!/fetch|XMLHttpRequest|https?/.test(exporterSrc), 'exporter.js 不含任何网络访问');

  // 只外发窗口内容：窗口外的特征串一律不得出现在任何起点的导出中
  const outsideMarkers = [';;NOTE', 'NOTE-32', 'T6&W', 'ABCDEFGH', 'GHIJKL'];
  for (let start = 2; start <= 5; start++) {
    const html = X.exportRecord(sample, start).html;
    for (const m of outsideMarkers) {
      ok(!html.includes(m), '起点 ' + start + '：导出不含窗口外内容 ' + JSON.stringify(m));
    }
  }
}

/* ---------- I. 换行处理 ---------- */
section('I. 换行处理');
eq(JSON.stringify(X.splitLines('a\r\nb\r\n')), JSON.stringify(['a', 'b']), 'CRLF 归一化');
eq(JSON.stringify(X.splitLines('a\n\n')), JSON.stringify(['a', '']), '中间空行保留、末尾换行不算行');
eq(X.exportRecord('x\n', 2).lineCount, 1, '单末尾换行只算一行');
eq(X.exportRecord('x', 2).html, '<pre>     </pre>', '单行短记录补 5 空格');

/* ---------- 汇总 ---------- */
console.log('\n========================================');
console.log('通过 ' + passed + ' 项，失败 ' + failed + ' 项');
process.exit(failed === 0 ? 0 : 1);
