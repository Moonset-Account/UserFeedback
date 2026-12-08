// tests/core.test.mjs
// Node 零依赖测试：直接运行 `node tests/core.test.mjs`（Node >= 16）。
// 覆盖：索引解析正常/边界、同高末位、夹具与布局预言、32/45 批次跨折叠区、
// 两状态几何读取预算协议（每标题至多 2 次、≤1984）、朴素基线 2048/2880 超预算回归。

import assert from 'node:assert/strict';
import {
  BUDGET_GEOMETRY_READS,
  BATCH_SIZE,
  STRESS_BATCH_SIZE,
  STATES,
  HEADING_COUNT,
  HEADING_IDS,
  TIE_GROUP_IDS,
  LAYOUT,
  HEADINGS,
  computeLayout,
  buildIndex,
  resolveIndex,
  bruteResolve,
  generateQueryYs,
  expectedIdsForYs,
  createLedger,
  IndexRuler,
  FakeGeometrySource,
  naiveLocateAll,
  evaluateBudget,
} from '../src/core.js';

let passed = 0;
let failed = 0;
const failures = [];
const timings = [];

function test(name, fn) {
  try {
    fn();
    passed += 1;
    console.log(`PASS  ${name}`);
  } catch (err) {
    failed += 1;
    failures.push({ name, message: err && err.message ? err.message : String(err) });
    console.log(`FAIL  ${name}\n      ${err && err.stack ? err.stack.split('\n').slice(0, 3).join('\n      ') : err}`);
  }
}

function approx(actual, expected, eps = 1e-9, msg) {
  assert.ok(Math.abs(actual - expected) <= eps, `${msg || 'approx'}: expected ${expected}, got ${actual}`);
}

// ---------------------------------------------------------------------------
// 1. 索引解析：正常路径与边界
// ---------------------------------------------------------------------------

const entries = [
  { id: 'h-01', order: 0, top: 24 },
  { id: 'h-02', order: 1, top: 120 },
  { id: 'h-03', order: 2, top: 260 },
  { id: 'tie-a', order: 6, top: 400 },
  { id: 'tie-b', order: 7, top: 400 },
  { id: 'tie-c', order: 8, top: 400 },
  { id: 'h-10', order: 9, top: 520 },
];
const index = buildIndex(entries);

test('空索引解析返回 null', () => {
  assert.equal(resolveIndex(buildIndex([]), 100), null);
});

test('y 早于第一个标题（含 y=0）返回 null —— 严格“之前”语义', () => {
  assert.equal(resolveIndex(index, 0), null);
  assert.equal(resolveIndex(index, 23), null);
});

test('y 恰好等于首标题顶部 → 命中首标题（边界等值）', () => {
  assert.equal(resolveIndex(index, 24).id, 'h-01');
});

test('两标题之间取前一个（y=119 → h-01；y=120 → h-02）', () => {
  assert.equal(resolveIndex(index, 119).id, 'h-01');
  assert.equal(resolveIndex(index, 120).id, 'h-02');
  assert.equal(resolveIndex(index, 259).id, 'h-02');
  assert.equal(resolveIndex(index, 260).id, 'h-03');
});

test('超过最后一个标题 → 最后一个', () => {
  assert.equal(resolveIndex(index, 520).id, 'h-10');
  assert.equal(resolveIndex(index, 99999).id, 'h-10');
});

test('buildIndex 不修改输入数组', () => {
  const input = [{ id: 'b', order: 1, top: 10 }, { id: 'a', order: 0, top: 10 }];
  const snapshot = JSON.stringify(input);
  buildIndex(input);
  assert.equal(JSON.stringify(input), snapshot);
});

// ---------------------------------------------------------------------------
// 2. 同高裁决：若干标题恰好同一高度 → 文档中最后一个为准
// ---------------------------------------------------------------------------

test('三标题同高且 y 恰为该高度 → 文档序最后 tie-c', () => {
  assert.equal(resolveIndex(index, 400).id, 'tie-c');
});

test('同高组之后任意 y → 仍为 tie-c（直到下一标题）', () => {
  assert.equal(resolveIndex(index, 401).id, 'tie-c');
  assert.equal(resolveIndex(index, 519).id, 'tie-c');
});

test('同高行前 1px → 同高组之前最近标题 h-03', () => {
  assert.equal(resolveIndex(index, 399).id, 'h-03');
});

test('乱序几何输入 + 同高 → 排序后仍取文档最后', () => {
  const shuffled = buildIndex([
    { id: 'last', order: 4, top: 77 },
    { id: 'first', order: 0, top: 77 },
    { id: 'mid', order: 2, top: 77 },
  ]);
  assert.equal(resolveIndex(shuffled, 77).id, 'last');
});

test('浮点相等的同高值同样按文档末位裁决', () => {
  const floatIdx = buildIndex([
    { id: 'f1', order: 0, top: 100 / 3 },
    { id: 'f2', order: 1, top: 100 / 3 },
  ]);
  assert.equal(resolveIndex(floatIdx, 100 / 3).id, 'f2');
});

test('二分索引与线性参考在密集网格上结果完全一致（含同高）', () => {
  let mismatches = 0;
  for (let y = -10; y <= 1200; y += 1) {
    const a = resolveIndex(index, y);
    const b = bruteResolve(entries, y);
    if ((a ? a.id : null) !== (b ? b.id : null)) mismatches += 1;
  }
  assert.equal(mismatches, 0, `mismatches=${mismatches}`);
});

// ---------------------------------------------------------------------------
// 3. 合成夹具与布局预言
// ---------------------------------------------------------------------------

test('夹具包含恰好 32 个标题且 id 唯一', () => {
  assert.equal(HEADINGS.length, 32);
  assert.equal(HEADING_COUNT, 32);
  assert.equal(new Set(HEADING_IDS).size, 32);
  assert.deepEqual(TIE_GROUP_IDS, ['h-07', 'h-08', 'h-09']);
});

test('布局预言：同高组三顶部严格相等', () => {
  const lay = computeLayout('expanded');
  const tops = TIE_GROUP_IDS.map((id) => lay.tops[id]);
  assert.equal(tops[0], tops[1]);
  assert.equal(tops[1], tops[2]);
});

test('布局预言：折叠只移除折叠主体及其后一个 gap，H12 顶部不变，H13 上移 448px', () => {
  const exp = computeLayout('expanded');
  const col = computeLayout('collapsed');
  assert.equal(exp.tops['h-12'], col.tops['h-12']);
  // 折叠主体 432 消失，且折叠项被 display:none 移除后少一个 16px flex gap。
  approx(exp.tops['h-13'] - col.tops['h-13'], LAYOUT.collapseBodyHeight + LAYOUT.gap);
  // H12 之后、H13 之前在展开态包含 46 标题高 + 16 gap + 432 主体 + 16 gap
  approx(exp.tops['h-13'] - exp.tops['h-12'], LAYOUT.headingHeight + LAYOUT.gap * 2 + LAYOUT.collapseBodyHeight);
  // 折叠态只剩 H12(46) + 一个 gap(16)
  approx(col.tops['h-13'] - col.tops['h-12'], LAYOUT.headingHeight + LAYOUT.gap);
});

test('布局预言：所有标题顶部单调不减（同高组允许相等）', () => {
  const lay = computeLayout('expanded');
  for (let i = 1; i < HEADING_IDS.length; i += 1) {
    assert.ok(lay.tops[HEADING_IDS[i]] >= lay.tops[HEADING_IDS[i - 1]], `${HEADING_IDS[i - 1]} -> ${HEADING_IDS[i]}`);
  }
});

test('32 批采样：数量正确、首点为 H01 顶部、末点不超过可滚动下限', () => {
  const lay = computeLayout('expanded');
  const ys = generateQueryYs(lay, BATCH_SIZE);
  assert.equal(ys.length, 32);
  assert.equal(ys[0], lay.tops['h-01']);
  assert.equal(ys[31], lay.maxScroll);
  assert.ok(ys.every((y) => Number.isInteger(y)));
});

test('32 批跨过折叠区：存在采样点落在 H12..H13 跨度内，且答案覆盖 H12 与 H13+', () => {
  const lay = computeLayout('expanded');
  const ys = generateQueryYs(lay, BATCH_SIZE);
  const inside = ys.filter((y) => y >= lay.tops['h-12'] && y < lay.tops['h-13']);
  assert.ok(inside.length >= 1, `折叠跨度内采样点数=${inside.length}`);
  const answers = expectedIdsForYs(lay, ys);
  assert.ok(answers.includes('h-12'));
  assert.ok(answers.some((id) => id && Number(id.slice(2)) >= 13));
});

test('折叠区 landmark 手工核对（展开/折叠分别）', () => {
  for (const state of STATES) {
    const lay = computeLayout(state);
    const at = (y) => bruteResolve(lay.entries, y)?.id || null;
    assert.equal(at(lay.tops['h-12']), 'h-12', `${state} H12 top`);
    assert.equal(at(lay.tops['h-12'] + 200), 'h-12', `${state} body +200`);
    assert.equal(at(lay.tops['h-13'] - 1), 'h-12', `${state} H13-1`);
    assert.equal(at(lay.tops['h-13']), 'h-13', `${state} H13 top`);
  }
});

// ---------------------------------------------------------------------------
// 4. 预算协议：缓存快照 + 二分，两状态合计每标题至多 2 次
// ---------------------------------------------------------------------------

test('预算协议：32 与 45 批次在两状态全部正确，几何读取合计 64、每标题恰 2 次', () => {
  const layouts = { expanded: computeLayout('expanded'), collapsed: computeLayout('collapsed') };
  const ledger = createLedger();
  const source = new FakeGeometrySource(layouts, ledger);
  const ruler = new IndexRuler(ledger);

  for (const state of STATES) {
    ruler.measure(state, source); // 每状态每标题读一次
    for (const size of [BATCH_SIZE, STRESS_BATCH_SIZE]) {
      const ys = generateQueryYs(layouts[state], size);
      const expected = expectedIdsForYs(layouts[state], ys);
      ys.forEach((y, i) => {
        const actual = ruler.answerId(state, y);
        assert.equal(actual, expected[i], `${state} n=${size} y=${y}: expected ${expected[i]} got ${actual}`);
      });
    }
  }

  assert.equal(ledger.headingReads, HEADING_COUNT * STATES.length, '标题几何读取总数应为 32×2=64');
  assert.equal(ledger.maxPerHeading(), 2, '单标题两状态最多读取 2 次');
  HEADING_IDS.forEach((id) => assert.equal(ledger.readsOf(id), 2, `${id} 应恰读 2 次`));

  const verdict = evaluateBudget(ledger);
  assert.equal(verdict.budget, BUDGET_GEOMETRY_READS);
  assert.ok(verdict.withinBudget, `64 <= 1984`);
  assert.ok(verdict.perHeadingAtMostTwo);
  assert.equal(ruler.resolveCalls, (BATCH_SIZE + STRESS_BATCH_SIZE) * STATES.length, '解析调用数与查询数一致，但不产生读取');
});

test('预算回归：题面数字关系 32×32×2=2048 超出 1984；优化值 64 远低于预算', () => {
  assert.equal(BUDGET_GEOMETRY_READS, 1984);
  const naive32 = HEADING_COUNT * BATCH_SIZE * STATES.length;
  const naive45 = HEADING_COUNT * STRESS_BATCH_SIZE * STATES.length;
  assert.equal(naive32, 2048);
  assert.equal(naive45, 2880);
  assert.ok(naive32 > BUDGET_GEOMETRY_READS, '朴素 32 批合计必须超出预算（复现题面）');
  assert.ok(naive45 > BUDGET_GEOMETRY_READS);
  assert.equal(naive32 - BUDGET_GEOMETRY_READS, 64, '超出量恰为一次双状态全量测量 64');
  assert.ok(HEADING_COUNT * STATES.length <= BUDGET_GEOMETRY_READS);
});

test('朴素基线实测计数：32 批=2048、45 批=2880，且结果全部正确', () => {
  const layouts = { expanded: computeLayout('expanded'), collapsed: computeLayout('collapsed') };
  for (const size of [BATCH_SIZE, STRESS_BATCH_SIZE]) {
    const ledger = createLedger();
    const source = new FakeGeometrySource(layouts, ledger);
    for (const state of STATES) {
      const ys = generateQueryYs(layouts[state], size);
      const expected = expectedIdsForYs(layouts[state], ys);
      const actual = naiveLocateAll(source, state, ys);
      assert.deepEqual(actual, expected, `朴素 ${size} 批 ${state} 答案应与参考一致`);
    }
    assert.equal(ledger.headingReads, HEADING_COUNT * size * STATES.length);
    assert.ok(ledger.headingReads > BUDGET_GEOMETRY_READS);
  }
});

test('缓存命中的定位路径不增加任何几何读取（重复查询只读快照）', () => {
  const layout = computeLayout('expanded');
  const ledger = createLedger();
  const source = new FakeGeometrySource({ expanded: layout, collapsed: computeLayout('collapsed') }, ledger);
  const ruler = new IndexRuler(ledger);
  ruler.measure('expanded', source);
  const readsAfterMeasure = ledger.headingReads;
  const ys = generateQueryYs(layout, STRESS_BATCH_SIZE);
  for (let repeat = 0; repeat < 10; repeat += 1) {
    ys.forEach((y) => ruler.answerId('expanded', y));
  }
  assert.equal(ledger.headingReads, readsAfterMeasure, '45×10 次重复查询后读取数不变');
});

// ---------------------------------------------------------------------------
// 5. 算法性能旁证（纯二分，32 个标题；阈值宽松，仅防退化）
// ---------------------------------------------------------------------------

test('性能旁证：10 万次二分解析耗时远低于 500ms', () => {
  const lay = computeLayout('expanded');
  const index = buildIndex(lay.entries);
  const ys = generateQueryYs(lay, 45);
  const t0 = process.hrtime.bigint();
  let sink = 0;
  for (let i = 0; i < 100000; i += 1) {
    sink += resolveIndex(index, ys[i % ys.length]).order;
  }
  const ms = Number(process.hrtime.bigint() - t0) / 1e6;
  timings.push({ name: '100k resolve', ms: Math.round(ms * 100) / 100, sink });
  assert.ok(ms < 500, `100k 次解析耗时 ${ms.toFixed(1)}ms 超过 500ms`);
});

// ---------------------------------------------------------------------------
// 汇总
// ---------------------------------------------------------------------------

console.log('\n------------------------------------------------------------');
for (const t of timings) console.log(`PERF  ${t.name}: ${t.ms} ms`);
console.log(`NODE_TEST_RESULT passed=${passed} failed=${failed} total=${passed + failed}`);
if (failed > 0) {
  console.log('\n失败用例：');
  for (const f of failures) console.log(`- ${f.name}: ${f.message}`);
  process.exit(1);
}
console.log('全部 Node 测试通过。');
process.exit(0);
