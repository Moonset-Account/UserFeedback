// tests/core.test.js
// 本地测试套件：不联网、不含真实数据，仅使用 src/synthetic.js 的合成输入。
// 同时可在 Node（node tests/core.test.js）与浏览器（tests/test.html）中运行。

import { clampWindow, mergeRanges, reviewTicket } from '../src/core.js';
import { auditResponse } from '../src/auditor.js';
import { reviewTicketLegacy } from '../src/legacy.js';
import { buildDataset, buildLargeDataset } from '../src/synthetic.js';

// ---------- 极简断言/测试运行器（Node 16 无内置 node:test） ----------
let passed = 0;
let failed = 0;
const failures = [];

function ok(cond, msg) {
  if (!cond) throw new Error(msg || '断言失败');
}
function eq(actual, expected, msg) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) throw new Error(`${msg || '值不匹配'}\n  期望: ${e}\n  实际: ${a}`);
}
function test(name, fn) {
  try {
    fn();
    passed += 1;
  } catch (err) {
    failed += 1;
    failures.push({ name, message: err.message });
  }
}
function assertThrows(fn, fragment) {
  let threw = false;
  try {
    fn();
  } catch (err) {
    threw = true;
    if (fragment && !String(err.message).includes(fragment)) {
      throw new Error(`报错信息不含 "${fragment}"，实际: ${err.message}`);
    }
  }
  if (!threw) throw new Error('预期抛错但未抛错');
}

// ---------- 测试夹具 ----------
const dataset = buildDataset();
const { sources, diagnostics, tickets } = dataset;
const byId = new Map(diagnostics.map((d) => [d.id, d]));

// 独立推导（测试内自己写一遍，不依赖 core / auditor）。
function expectedLineSet(ids, radius) {
  const map = new Map();
  for (const id of ids) {
    const d = byId.get(id);
    const max = sources.find((s) => s.unitId === d.unitId).lines.length;
    if (!map.has(d.unitId)) map.set(d.unitId, new Set());
    for (let l = Math.max(1, d.line - radius); l <= Math.min(max, d.line + radius); l += 1) {
      map.get(d.unitId).add(l);
    }
  }
  return map;
}

// ---------- 1. 正常条件 ----------
test('窗口裁剪：首行/末行/中间行', () => {
  eq(clampWindow(1, 1, 60), [1, 2], '首行裁剪');
  eq(clampWindow(60, 1, 60), [59, 60], '末行裁剪');
  eq(clampWindow(30, 1, 60), [29, 31], '中间行');
});

test('区间合并：重叠/相接合并，间隙保留', () => {
  eq(mergeRanges([[1, 3], [3, 5], [10, 12]]), [[1, 5], [10, 12]], '重叠与相接');
  eq(mergeRanges([[10, 12], [1, 2], [3, 4]]), [[1, 4], [10, 12]], '乱序输入');
  eq(mergeRanges([[1, 2], [4, 5]]), [[1, 2], [4, 5]], '间隙不得被填补');
});

test('九行夹具：命中行 8/15/22/29 在 radius=1 的间隙恰为 9 行', () => {
  const ids = ['D01', 'D02', 'D03', 'D04'];
  eq(ids.map((id) => byId.get(id).line), [8, 15, 22, 29], '夹具命中行固定');
  const expected = expectedLineSet(ids, 1);
  const allowed = expected.get('U0');
  const gapLines = [];
  for (let l = 7; l <= 30; l += 1) if (!allowed.has(l)) gapLines.push(l);
  eq(gapLines, [10, 11, 12, 17, 18, 19, 24, 25, 26], '九条间隙行');
  eq(gapLines.length, 9, '题面数字复现');
});

test('新实现对九行夹具：零额外披露且审计通过', () => {
  const ticket = tickets.find((t) => t.id === 'T1-regression');
  const res = reviewTicket({ ticket, diagnostics, sources, radius: 1 });
  const audit = auditResponse({ response: res, diagnostics, sources, radius: 1 });
  ok(audit.pass, `审计失败: ${audit.violations.join('; ')}`);
  eq(audit.extraDisclosedLines, 0, '额外披露行数');
  // 获准行 = 4 个窗口 × 3 行 = 12 行（窗口互不相接）。
  eq(res.stats.disclosedLineCount, 12, '披露行数');
  const disclosed = new Set(res.units[0].lines.map((r) => r.line));
  for (const gap of [10, 11, 12, 17, 18, 19, 24, 25, 26]) {
    ok(!disclosed.has(gap), `间隙行 L${gap} 不得出现`);
  }
});

test('旧版缺陷参考实现恰好多带出 9 行，并被独立审计拦截', () => {
  const ticket = tickets.find((t) => t.id === 'T1-regression');
  const legacy = reviewTicketLegacy({ ticket, diagnostics, sources, radius: 1 });
  eq(legacy.stats.disclosedLineCount, 24, '旧版填满 7..30 共 24 行');
  const audit = auditResponse({ response: legacy, diagnostics, sources, radius: 1 });
  ok(!audit.pass, '旧版必须审计不通过');
  eq(audit.extraDisclosedLines, 9, '九行越界被审计捕获');
});

test('32 条交错诊断全量工单：零额外披露，审计通过', () => {
  const ticket = tickets.find((t) => t.id === 'T3-all-32');
  const res = reviewTicket({ ticket, diagnostics, sources, radius: 1 });
  const audit = auditResponse({ response: res, diagnostics, sources, radius: 1 });
  ok(audit.pass, `审计失败: ${audit.violations.join('; ')}`);
  eq(audit.extraDisclosedLines, 0, '额外披露行数');
  eq(res.stats.hitCount, 32, '32 条命中全部保留');
  eq(res.stats.diagnosticCount, 32, '诊断计数');
});

test('跨单元隔离：各单元只出现自己的获准行，无串单元文本', () => {
  const ticket = tickets.find((t) => t.id === 'T2-interleaved-8');
  const res = reviewTicket({ ticket, diagnostics, sources, radius: 1 });
  const audit = auditResponse({ response: res, diagnostics, sources, radius: 1 });
  ok(audit.pass, `审计失败: ${audit.violations.join('; ')}`);
  const seenUnits = new Set(res.units.map((u) => u.unitId));
  eq([...seenUnits].sort(), ['U0', 'U1', 'U2', 'U3'], '四个单元均出现');
  for (const unit of res.units) {
    for (const row of unit.lines) {
      ok(row.text.includes(unit.unitId.toLowerCase()), '文本必须属于本单元');
    }
  }
});

test('重复引用去重：重叠行只出现一次', () => {
  const ticket = tickets.find((t) => t.id === 'T4-duplicate-refs');
  const res = reviewTicket({ ticket, diagnostics, sources, radius: 1 });
  eq(res.stats.diagnosticCount, 4, '重复 ID 去重为 4');
  const allLines = res.units.flatMap((u) => u.lines.map((r) => `${u.unitId}:${r.line}`));
  eq(new Set(allLines).size, allLines.length, '披露行无重复');
  eq(res.hits.length, 4, '摘要同样去重');
});

test('公开摘要保留每个命中的原始单元/行/列，坐标不重编号', () => {
  const ticket = tickets.find((t) => t.id === 'T2-interleaved-8');
  const res = reviewTicket({ ticket, diagnostics, sources, radius: 1 });
  eq(
    res.hits.map((h) => [h.unitId, h.line, h.column]),
    ticket.diagnosticIds.map((id) => {
      const d = byId.get(id);
      return [d.unitId, d.line, d.column];
    }),
    '坐标与源诊断逐字一致',
  );
});

// ---------- 2. 边界条件 ----------
test('边界 radius=0：仅命中行本身', () => {
  const ticket = { id: 'EDGE0', diagnosticIds: ['D01'] };
  const res = reviewTicket({ ticket, diagnostics, sources, radius: 0 });
  eq(res.units[0].ranges, [[8, 8]], '单窗口退化为一行');
  eq(res.stats.disclosedLineCount, 1, '只披露 1 行');
  const audit = auditResponse({ response: res, diagnostics, sources, radius: 0 });
  ok(audit.pass, `审计失败: ${audit.violations.join('; ')}`);
});

test('边界：命中首行与末行时窗口被裁剪到单元范围内', () => {
  const edgeSources = [
    {
      unitId: 'E0',
      name: 'synthetic/edge.ts',
      lines: Array.from({ length: 5 }, (_, i) => ({
        line: i + 1,
        text: `token e0-${String(i + 1).padStart(3, '0')}`,
      })),
    },
  ];
  const edgeDiagnostics = [
    { id: 'ED1', unitId: 'E0', rule: 'no-eval', line: 1, column: 1, message: '首行' },
    { id: 'ED2', unitId: 'E0', rule: 'no-eval', line: 5, column: 2, message: '末行' },
  ];
  const res = reviewTicket({
    ticket: { id: 'EDGE1', diagnosticIds: ['ED1', 'ED2'] },
    diagnostics: edgeDiagnostics,
    sources: edgeSources,
    radius: 1,
  });
  eq(res.hits[0].window, [1, 2], '首行窗口被裁剪');
  eq(res.hits[1].window, [4, 5], '末行窗口被裁剪');
  eq(res.units[0].ranges, [[1, 2], [4, 5]], '两段窗口不相连');
  eq(res.stats.disclosedLineCount, 4, '第 3 行在间隙中不得披露');
  const audit = auditResponse({ response: res, diagnostics: edgeDiagnostics, sources: edgeSources, radius: 1 });
  ok(audit.pass, `审计失败: ${audit.violations.join('; ')}`);
});

test('边界：窗口刚好首尾相接时合并为一段，行仍只出现一次', () => {
  const touchSources = [
    {
      unitId: 'E1',
      name: 'synthetic/touch.ts',
      lines: Array.from({ length: 6 }, (_, i) => ({
        line: i + 1,
        text: `token e1-${String(i + 1).padStart(3, '0')}`,
      })),
    },
  ];
  const touchDiagnostics = [
    { id: 'TD1', unitId: 'E1', rule: 'x', line: 2, column: 1, message: 'a' },
    { id: 'TD2', unitId: 'E1', rule: 'x', line: 4, column: 1, message: 'b' },
  ];
  const res = reviewTicket({
    ticket: { id: 'EDGE2', diagnosticIds: ['TD1', 'TD2'] },
    diagnostics: touchDiagnostics,
    sources: touchSources,
    radius: 1,
  });
  eq(res.units[0].ranges, [[1, 5]], '窗口 [1,3] 与 [3,5] 相接合并');
  eq(res.units[0].lines.map((r) => r.line), [1, 2, 3, 4, 5], '无重复无缺行');
});

test('边界：空工单返回空节选，审计通过且披露为零', () => {
  const res = reviewTicket({
    ticket: { id: 'EMPTY', diagnosticIds: [] },
    diagnostics,
    sources,
    radius: 1,
  });
  eq(res.units, [], '无单元');
  eq(res.hits, [], '无摘要');
  eq(res.stats.disclosedLineCount, 0, '零披露');
  const audit = auditResponse({ response: res, diagnostics, sources, radius: 1 });
  ok(audit.pass, `审计失败: ${audit.violations.join('; ')}`);
});

test('改变窗口距离：radius 0..5 全部零额外披露、审计通过', () => {
  const ticket = tickets.find((t) => t.id === 'T1-regression');
  for (let radius = 0; radius <= 5; radius += 1) {
    const res = reviewTicket({ ticket, diagnostics, sources, radius });
    const audit = auditResponse({ response: res, diagnostics, sources, radius });
    ok(audit.pass, `radius=${radius} 审计失败: ${audit.violations.join('; ')}`);
    eq(audit.extraDisclosedLines, 0, `radius=${radius} 额外披露`);

    // 独立交叉校验：披露集合必须等于测试自己推导的并集。
    const expected = expectedLineSet(ticket.diagnosticIds, radius).get('U0');
    const actual = new Set(res.units[0].lines.map((r) => r.line));
    eq(actual.size, expected.size, `radius=${radius} 行数一致`);
    for (const l of expected) ok(actual.has(l), `radius=${radius} 缺少 L${l}`);
  }
});

test('旧版缺陷对照：窗口间仍有间隙（radius 0..2）时必被审计拦截；窗口相接后缺陷自然消失', () => {
  const ticket = tickets.find((t) => t.id === 'T1-regression');
  // 命中行间距为 7：radius<=2 时窗口之间存在间隙，旧版填满跨度必然越界；
  // radius>=3 时窗口首尾相接，正确并集本身连续，旧版恰好不再多带行。
  const expectedExtra = { 0: 18, 1: 9, 2: 6, 3: 0, 4: 0, 5: 0 };
  for (let radius = 0; radius <= 5; radius += 1) {
    const legacy = reviewTicketLegacy({ ticket, diagnostics, sources, radius });
    const legacyAudit = auditResponse({ response: legacy, diagnostics, sources, radius });
    eq(legacyAudit.extraDisclosedLines, expectedExtra[radius], `radius=${radius} 旧版越界行数`);
    if (expectedExtra[radius] > 0) {
      ok(!legacyAudit.pass, `radius=${radius} 旧版缺陷应被拦截`);
    } else {
      ok(legacyAudit.pass, `radius=${radius} 窗口相接后无间隙可泄露`);
    }
  }
});

test('全文扫描：范围外行的原文不出现在 JSON 返回体任何位置', () => {
  const ticket = tickets.find((t) => t.id === 'T1-regression');
  const res = reviewTicket({ ticket, diagnostics, sources, radius: 1 });
  const serialized = JSON.stringify(res);
  const allowed = expectedLineSet(ticket.diagnosticIds, 1).get('U0');
  const u0 = sources.find((s) => s.unitId === 'U0');
  for (const row of u0.lines) {
    if (!allowed.has(row.line)) {
      ok(!serialized.includes(row.text), `L${row.line} 原文不得出现在返回体`);
    }
  }
});

test('防御守卫：白名单外的行读取路径直接抛错（由构造保证）', () => {
  // 非法输入与非法窗口距离必须被拒绝，而不是静默返回全文。
  assertThrows(
    () => reviewTicket({
      ticket: { id: 'BAD', diagnosticIds: ['NOPE'] },
      diagnostics, sources, radius: 1,
    }),
    '不存在的诊断',
  );
  assertThrows(
    () => clampWindow(3, -1, 60),
    '非法窗口距离',
  );
  assertThrows(
    () => clampWindow(0, 1, 60),
    '非法命中行',
  );
  assertThrows(
    () => clampWindow(61, 1, 60),
    '非法命中行',
  );
  assertThrows(
    () => reviewTicket({
      ticket: { id: 'BAD2', diagnosticIds: ['X1'] },
      diagnostics: [{ id: 'X1', unitId: 'U0', rule: 'x', line: 999, column: 1, message: '越界' }],
      sources,
      radius: 1,
    }),
    '超出单元',
  );
});

test('JSON 往返后结构与坐标不变', () => {
  const ticket = tickets.find((t) => t.id === 'T3-all-32');
  const res = reviewTicket({ ticket, diagnostics, sources, radius: 1 });
  const round = JSON.parse(JSON.stringify(res));
  eq(round.hits, res.hits, '摘要可序列化且不变');
  eq(round.stats, res.stats, '统计可序列化且不变');
});

// ---------- 3. 性能（规模与输出体上限） ----------
test('性能：1000 条诊断 / 100 单元规模下快速完成且披露有界', () => {
  const large = buildLargeDataset(100, 10);
  eq(large.diagnostics.length, 1000, '规模夹具');
  const start = Date.now();
  const res = reviewTicket({
    ticket: large.ticket,
    diagnostics: large.diagnostics,
    sources: large.sources,
    radius: 1,
  });
  const elapsed = Date.now() - start;
  const audit = auditResponse({
    response: res,
    diagnostics: large.diagnostics,
    sources: large.sources,
    radius: 1,
  });
  ok(audit.pass, `大规模审计失败: ${audit.violations.join('; ')}`);
  eq(audit.extraDisclosedLines, 0, '大规模零额外披露');
  // 每窗口至多 3 行，披露行数 ≤ 3000；间隙再多也不会抬高输出体。
  ok(res.stats.disclosedLineCount <= 3000, '输出体随命中数有界而非随源码规模膨胀');
  const budget = typeof globalThis.window === 'undefined' ? 500 : 1500;
  ok(elapsed <= budget, `耗时 ${elapsed}ms 超过预算 ${budget}ms`);
});

// ---------- 结果输出 ----------
const summary = { passed, failed, failures };
if (typeof globalThis.window === 'undefined') {
  for (const f of failures) console.error(`✗ ${f.name}\n  ${f.message}`);
  console.log(`\n测试结果: ${passed} 通过 / ${failed} 失败，共 ${passed + failed} 项`);
  if (failed > 0) globalThis.process.exitCode = 1;
}
if (typeof globalThis.__testReport !== 'undefined') {
  globalThis.__testReport = summary;
}
export default summary;
