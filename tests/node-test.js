#!/usr/bin/env node
/*!
 * Node 侧逻辑测试（无 DOM 依赖）：32 组用例逐项复核。
 * 运行：node tests/node-test.js
 */
'use strict';

const path = require('path');
const core = require(path.join(__dirname, '..', 'src', 'core.js'));
const fixture = require(path.join(__dirname, '..', 'src', 'fixture.js'));
const naive = require(path.join(__dirname, '..', 'src', 'naive.js'));

let pass = 0;
let fail = 0;
const failures = [];

function ok(cond, msg) {
  if (cond) { pass += 1; }
  else { fail += 1; failures.push(msg); console.error('  ✗ ' + msg); }
}

function isSubsequence(part, whole) {
  let i = 0;
  for (let j = 0; j < whole.length && i < part.length; j++) {
    if (part.charCodeAt(i) === whole.charCodeAt(j)) i++;
  }
  return i === part.length;
}

// 纯码元扫描检测孤立代理（不依赖后行断言，兼容旧引擎）
function hasLoneSurrogate(s) {
  for (let i = 0; i < s.length; i++) {
    const c = s.charCodeAt(i);
    if (c >= 0xD800 && c <= 0xDBFF) {
      const n = i + 1 < s.length ? s.charCodeAt(i + 1) : 0;
      if (!(n >= 0xDC00 && n <= 0xDFFF)) return true;
    } else if (c >= 0xDC00 && c <= 0xDFFF) {
      const p = i > 0 ? s.charCodeAt(i - 1) : 0;
      if (!(p >= 0xD800 && p <= 0xDBFF)) return true;
    }
  }
  return false;
}

const cases = fixture.buildCases();
ok(cases.length === 32, '用例总数应为 32（实际 ' + cases.length + '）');

let totalNaiveExcess = 0;
const pairByScenario = {};

cases.forEach(function (tc) {
  const tag = '[' + tc.caseId + ']';
  const doc = tc.doc;
  const selectionLen = tc.end - tc.start;
  const rangeText = doc.fullText.slice(tc.start, tc.end);

  // 1. 主实现与独立参考实现必须一致（正/逆向归一化后相同）
  const guard = core.extractAuthorized(doc, tc.anchor, tc.focus);
  const ref = core.referenceExtract(doc, tc.anchor, tc.focus);
  ok(guard === ref, tag + ' 主路径与逐码元参考实现一致');

  // 2. 逆向/正向输出一致
  pairByScenario[tc.scenarioId] = pairByScenario[tc.scenarioId] || {};
  pairByScenario[tc.scenarioId][tc.direction] = guard;

  // 3. 长度不得超过实际获准选区长度
  ok(guard.length <= selectionLen,
    tag + ' 授权输出长度 ' + guard.length + ' ≤ 实际选区长度 ' + selectionLen);

  // 4. 公开文本不含内部编号
  ok(!core.INTERNAL_ID_PATTERN.test(guard), tag + ' 输出不含内部编号 nid-xxxx');

  // 5. 不含任何私有 run 的文本
  const privateTexts = doc.runs
    .filter(function (r) { return r.visibility === 'private' && r.text.length; })
    .map(function (r) { return r.text; });
  const leaked = privateTexts.filter(function (t) { return guard.indexOf(t) !== -1; });
  ok(leaked.length === 0, tag + ' 私有节点文本零泄露');

  // 6. 输出是选区文本的子序列（证明没有造字、没有外扩）
  ok(isSubsequence(guard, rangeText), tag + ' 输出为实际选区文本的子序列');

  // 7. 无孤立代理（星型字符完整性）
  ok(!hasLoneSurrogate(guard), tag + ' 不切断 emoji 代理对');

  // 7b. 所有选区边界都不切开代理对
  const startRun = doc.runs.filter(function (r) { return tc.start >= r.start && tc.start <= r.end; })[0];
  const endRun = doc.runs.filter(function (r) { return tc.end >= r.start && tc.end <= r.end; })[0];
  ok(core.isBoundarySafe(startRun.text, tc.start - startRun.start),
    tag + ' 起点不切开代理对');
  ok(core.isBoundarySafe(endRun.text, tc.end - endRun.start),
    tag + ' 终点不切开代理对');

  // 8. 朴素整段复制的超额量复核
  const naiveText = naive.naiveBlockCopy(doc, tc.anchor, tc.focus);
  const excess = naiveText.length - selectionLen;
  if (tc.collapsed) {
    ok(naiveText === '' && excess === 0, tag + ' 折叠选区朴素实现也为空');
  } else {
    const expectedExcess = tc.headPad + tc.tailPad;
    ok(excess === expectedExcess,
      tag + ' 朴素复制超额 ' + excess + ' 应等于半段量 ' + expectedExcess);
    totalNaiveExcess += excess;
    ok(naiveText.length > selectionLen, tag + ' 朴素复制确实比实际选区长');
  }

  // 9. 场景专属检查
  if (tc.check) {
    let checkOk = false;
    try { checkOk = !!tc.check(doc, tc.start, tc.end, guard); } catch (e) { checkOk = false; }
    ok(checkOk, tag + ' 场景专属检查通过: ' + tc.name);
  }

  // 10. 折叠选区边界
  if (tc.collapsed) {
    ok(guard === '', tag + ' 折叠选区授权输出为空字符串');
    ok(selectionLen === 0, tag + ' 折叠选区长度为 0');
  }
});

// 11. 16 组正/逆向两两一致
Object.keys(pairByScenario).forEach(function (sid) {
  const p = pairByScenario[sid];
  ok(p.forward === p.backward, '[' + sid + '] 正向与逆向选区输出完全一致');
});

// 12. 题面关键数字：32 组局部复制朴素实现总超额恰为 278
ok(totalNaiveExcess === 278,
  '32 组朴素“整段复制”总超额应为 278（实际 ' + totalNaiveExcess + '）');

// 13. 防御实现 32 组总外发量不超过总获准选区长度
const totals = cases.reduce(function (acc, tc) {
  acc.guard += core.extractAuthorized(tc.doc, tc.anchor, tc.focus).length;
  acc.selection += tc.end - tc.start;
  return acc;
}, { guard: 0, selection: 0 });
ok(totals.guard <= totals.selection,
  '防御实现总外发 ' + totals.guard + ' ≤ 总获准选区长度 ' + totals.selection);

// 14. 缺陷对照：朴素实现在含私有内容的场景中泄露内部编号/密文
const leakCases = cases.filter(function (tc) {
  return tc.doc.runs.some(function (r) { return r.visibility === 'private'; });
});
const naiveLeakCount = leakCases.filter(function (tc) {
  const t = naive.naiveBlockCopy(tc.doc, tc.anchor, tc.focus);
  return /nid-\d{4}/.test(t) || t.indexOf('机密') !== -1;
}).length;
ok(naiveLeakCount > 0,
  '对照：朴素实现在 ' + naiveLeakCount + ' 组含私有内容用例中泄露内部编号/密文（缺陷可复现）');
ok(leakCases.every(function (tc) {
  return !/nid-\d{4}/.test(core.extractAuthorized(tc.doc, tc.anchor, tc.focus));
}), '防御实现在全部含私有内容用例中零内部编号');

// 15. 额外边界：选区只覆盖单个私有 run 时授权输出为空
(function () {
  const doc = fixture.buildDoc([
    { runs: [fixture.P('公开前缀文字内容')] },
    { runs: [fixture.V('nid-7777 整段机密内容不可外发文字')] },
    { runs: [fixture.P('公开后缀文字内容')] }
  ]);
  const priv = doc.runs.filter(function (r) { return r.visibility === 'private'; })[0];
  const out = core.extractAuthorized(doc, priv.start + 2, priv.end - 2);
  ok(out === '', '选区完全位于私有 run 内时输出为空');
})();

// 16. 额外边界：仅选中公开换行 run 时保留换行
(function () {
  const doc = fixture.buildDoc([
    { runs: [fixture.P('第一段公开文字')] },
    { runs: [fixture.P('第二段公开文字')] }
  ]);
  const nl = doc.runs.filter(function (r) { return r.kind === 'nl'; })[0];
  const out = core.extractAuthorized(doc, nl.start, nl.end);
  ok(out === '\n', '仅选中换行时保留换行字符');
})();

// 17. 额外边界：非法位置防御
(function () {
  const doc = fixture.buildDoc([{ runs: [fixture.P('简短公开文字')] }]);
  let threw = false;
  try { core.extractAuthorized(doc, 0, doc.length + 1); } catch (e) { threw = true; }
  ok(threw, '越界选区位置被拒绝');
})();

// 18. 性能：大文档上的提取耗时与输出上限
(function () {
  const big = fixture.buildLargeDoc(2000);
  const start = big.blockRanges[50].start + 4;
  const end = big.blockRanges[1950].textEnd - 4;
  const t0 = process.hrtime.bigint();
  const out = core.extractAuthorized(big, start, end);
  const ms = Number(process.hrtime.bigint() - t0) / 1e6;
  ok(ms < 100, '2000 段大文档提取耗时 ' + ms.toFixed(2) + 'ms < 100ms');
  ok(out.length <= end - start, '大文档输出不超过实际选区长度（' + out.length + ' ≤ ' + (end - start) + '）');
  ok(!/nid-\d{4}/.test(out), '大文档输出不含内部编号');
  // 大文档参考实现交叉验证（规模小一点，避免无意义耗时）
  const mid = fixture.buildLargeDoc(300);
  const a = core.extractAuthorized(mid, mid.blockRanges[10].start + 2, mid.blockRanges[280].textEnd - 2);
  const b = core.referenceExtract(mid, mid.blockRanges[10].start + 2, mid.blockRanges[280].textEnd - 2);
  ok(a === b, '300 段文档主路径与参考实现一致');
})();

console.log('----------------------------------------');
console.log('用例数: 32（16 场景 × 正/逆向）');
console.log('断言通过: ' + pass + '，失败: ' + fail);
console.log('朴素整段复制总超额: ' + totalNaiveExcess + ' 字符单位（题面要求 278）');
console.log('防御实现总外发/总获准: ' + totals.guard + ' / ' + totals.selection);
if (fail > 0) {
  console.error('\n失败项:');
  failures.forEach(function (f) { console.error(' - ' + f); });
  process.exit(1);
}
console.log('\n全部通过 ✓');
