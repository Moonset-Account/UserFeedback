// src/benchmark.js
// 浏览器端完整核验流程：在真实 DOM 上执行题面协议并产出结构化报告。
// 主页面 src/app.js 与 tests/browser-test.js 共用本流程。

import {
  BATCH_SIZE,
  STRESS_BATCH_SIZE,
  STATES,
  HEADING_IDS,
  TIE_GROUP_IDS,
  COLLAPSE_HEADER_ID,
  LAYOUT,
  BUDGET_GEOMETRY_READS,
  computeLayout,
  generateQueryYs,
  expectedIdsForYs,
  IndexRuler,
  createLedger,
  evaluateBudget,
  naiveLocateAll,
  titleOf,
} from './core.js';
import { DomGeometrySource, installRectCallSpy } from './dom-reader.js';

/**
 * 运行完整核验。
 * @param {{scroller:HTMLElement, content:HTMLElement, setCollapsed:(c:boolean)=>void}} doc
 *        renderDocument() 返回的文档控制器。
 * @returns {object} 结构化报告（同时供页面渲染与无头脚本解析）
 */
export function runFullVerification(doc) {
  const checks = [];
  const addCheck = (name, ok, detail = '') => checks.push({ name, ok: Boolean(ok), detail: String(detail) });

  const layouts = {
    expanded: computeLayout('expanded'),
    collapsed: computeLayout('collapsed'),
  };

  // -------------------------------------------------------------------------
  // 0) 真实 DOM 几何 vs 确定性布局预言（32 标题 × 2 状态）
  // -------------------------------------------------------------------------
  const fidelity = [];
  for (const state of STATES) {
    doc.setCollapsed(state === 'collapsed');
    const probeLedger = createLedger();
    const probeSource = new DomGeometrySource(doc.content, probeLedger);
    const tops = probeSource.measureAll(state, HEADING_IDS);
    for (const id of HEADING_IDS) {
      const measured = tops.get(id);
      const oracle = layouts[state].tops[id];
      fidelity.push({ state, id, measured, oracle, delta: Math.abs(measured - oracle) });
    }
  }
  const maxDelta = fidelity.reduce((m, f) => Math.max(m, f.delta), 0);
  addCheck(
    '真实 DOM 几何与布局预言一致（32 标题 × 2 状态，容差 0.5px）',
    maxDelta <= 0.5,
    `最大偏差 ${maxDelta.toFixed(4)}px`,
  );

  // -------------------------------------------------------------------------
  // 1) 缓存快照 + 二分定位：每个状态只测量一次，随后 32 / 45 次查询零几何读取
  // -------------------------------------------------------------------------
  const cachedLedger = createLedger();
  const cachedSource = new DomGeometrySource(doc.content, cachedLedger);
  const cachedRuler = new IndexRuler(cachedLedger);

  const spy = installRectCallSpy();
  const batches = {};
  try {
    for (const state of STATES) {
      doc.setCollapsed(state === 'collapsed');
      cachedRuler.measure(state, cachedSource); // 每标题几何读取恰好 1 次
      batches[state] = {};
      for (const size of [BATCH_SIZE, STRESS_BATCH_SIZE]) {
        const layout = layouts[state];
        const ys = generateQueryYs(layout, size, LAYOUT.scrollViewHeight);
        const expected = expectedIdsForYs(layout, ys);
        const rows = ys.map((y, i) => {
          const actualId = cachedRuler.answerId(state, y);
          return {
            i: i + 1,
            y,
            expectedId: expected[i],
            expectedTitle: titleOf(expected[i] || ''),
            actualId,
            actualTitle: titleOf(actualId || ''),
            ok: actualId === expected[i],
          };
        });
        batches[state][size] = {
          size,
          rows,
          passed: rows.filter((r) => r.ok).length,
          total: size,
          failed: rows.filter((r) => !r.ok),
        };
      }
    }
  } finally {
    spy.stop();
  }
  const cachedRectCalls = spy.calls;

  for (const state of STATES) {
    addCheck(
      `缓存索引 · ${state === 'expanded' ? '折叠前' : '折叠后'} 32 次定位全部正确`,
      batches[state][BATCH_SIZE].passed === BATCH_SIZE,
      `${batches[state][BATCH_SIZE].passed}/${BATCH_SIZE}`,
    );
    addCheck(
      `缓存索引 · ${state === 'expanded' ? '折叠前' : '折叠后'} 45 次定位全部正确`,
      batches[state][STRESS_BATCH_SIZE].passed === STRESS_BATCH_SIZE,
      `${batches[state][STRESS_BATCH_SIZE].passed}/${STRESS_BATCH_SIZE}`,
    );
  }

  // -------------------------------------------------------------------------
  // 2) 同高边界：真实测量中 H07/H08/H09 顶部严格相等，裁决取文档最后 H09
  // -------------------------------------------------------------------------
  const expIndex = cachedRuler.indexes.get('expanded').entries;
  const tieEntries = TIE_GROUP_IDS.map((id) => expIndex.find((e) => e.id === id));
  const [tie07, tie08, tie09] = tieEntries.map((e) => e.top);
  const tieExactEqual = tie07 === tie08 && tie08 === tie09;
  const tieWinner = cachedRuler.answerId('expanded', tie09);
  addCheck('同高组 H07/H08/H09 真实几何顶部完全相等', tieExactEqual, `tops=${tie07}, ${tie08}, ${tie09}`);
  addCheck('同高恰在该高度时，索引尺返回文档中最后一个标题 H09', tieWinner === 'h-09', `实际=${tieWinner}`);
  const beforeTie = cachedRuler.answerId('expanded', tie09 - 1);
  addCheck('同高行前 1px（行外间隙）返回前一标题 H06', beforeTie === 'h-06', `实际=${beforeTie}`);

  // -------------------------------------------------------------------------
  // 3) 折叠区 landmark：折叠前后分别核对 H12 / 折叠主体内部 / H13 边界
  // -------------------------------------------------------------------------
  const landmarkProbes = [];
  for (const state of STATES) {
    const layout = layouts[state];
    const c12 = layout.tops[COLLAPSE_HEADER_ID];
    const c13 = layout.tops['h-13'];
    const probes = [
      { name: `${state} · 恰在 H12 顶部`, y: c12, expect: 'h-12' },
      { name: `${state} · H12 行内中部`, y: c12 + 20, expect: 'h-12' },
      { name: `${state} · H13 前 1px`, y: c13 - 1, expect: 'h-12' },
      { name: `${state} · 恰在 H13 顶部`, y: c13, expect: 'h-13' },
    ];
    if (state === 'expanded') {
      // 展开态：H12+200 落在 432px 折叠主体内部，最近标题仍是 H12。
      probes.splice(2, 0, { name: `${state} · 折叠区主体内部（H12+200）`, y: c12 + 200, expect: 'h-12' });
    } else {
      // 折叠态：主体与一个间隙消失，同一偏移 H12+200 已落入 H13 区间——前后对照。
      probes.splice(2, 0, { name: `${state} · 原主体位置重排后（H12+200）→ H13`, y: c12 + 200, expect: 'h-13' });
    }
    for (const p of probes) {
      const actual = cachedRuler.answerId(state, p.y);
      landmarkProbes.push({ ...p, actual, ok: actual === p.expect });
      addCheck(p.name, actual === p.expect, `y=${p.y} 期望=${p.expect} 实际=${actual}`);
    }
  }

  // 折叠导致 H13 上移 = 折叠主体高度 432 + 被移除折叠项带走的一个 flex gap 16 = 448px
  const shift = layouts.expanded.tops['h-13'] - layouts.collapsed.tops['h-13'];
  addCheck(
    '折叠后 H13 及之后标题整体上移 448px（主体 432 + 间隙 16）',
    shift === LAYOUT.collapseBodyHeight + LAYOUT.gap,
    `shift=${shift}px`,
  );

  // -------------------------------------------------------------------------
  // 4) 预算裁决（缓存协议：两状态合计每标题只读 2 次）
  // -------------------------------------------------------------------------
  const budget = evaluateBudget(cachedLedger);
  const everyHeadingTwice = HEADING_IDS.every((id) => cachedLedger.readsOf(id) === 2);
  addCheck(
    '两状态合计每个标题几何位置恰好读取 2 次（每状态 1 次）',
    everyHeadingTwice,
    `总标题读取=${budget.headingReads}，单标题最大=${budget.maxPerHeading}`,
  );
  addCheck(
    `优化协议几何读取合计 ${budget.headingReads} ≤ 预算 ${budget.budget}`,
    budget.withinBudget,
    `标题级读取 ${budget.headingReads}（另有容器原点读取 ${budget.containerReads} 次）`,
  );
  addCheck(
    `查询数增至 ${STRESS_BATCH_SIZE} 后读取数不变，预算仍守住`,
    budget.headingReads === HEADING_IDS.length * STATES.length && budget.withinBudget,
    `32+45 批次共 ${cachedRuler.resolveCalls} 次解析，几何读取仍为 ${budget.headingReads}`,
  );
  addCheck(
    `缓存测量窗口内原始 getBoundingClientRect 调用 ${cachedRectCalls} 次（=2×(1 容器+32 标题)）`,
    cachedRectCalls === STATES.length * (1 + HEADING_IDS.length),
    `spy 实测=${cachedRectCalls}`,
  );

  // -------------------------------------------------------------------------
  // 5) 朴素基线对照（独立台账，真实逐查询全量几何读取）
  //    复现题面：32 次定位 × 32 标题 × 2 状态 = 2048 > 1984
  // -------------------------------------------------------------------------
  const naive = {};
  for (const size of [BATCH_SIZE, STRESS_BATCH_SIZE]) {
    const ledger = createLedger();
    const source = new DomGeometrySource(doc.content, ledger);
    const perState = {};
    for (const state of STATES) {
      doc.setCollapsed(state === 'collapsed');
      const layout = layouts[state];
      const ys = generateQueryYs(layout, size, LAYOUT.scrollViewHeight);
      const expected = expectedIdsForYs(layout, ys);
      const actual = naiveLocateAll(source, state, ys);
      const rows = ys.map((y, i) => ({
        i: i + 1,
        y,
        expectedId: expected[i],
        actualId: actual[i],
        ok: actual[i] === expected[i],
      }));
      perState[state] = { size, rows, passed: rows.filter((r) => r.ok).length, total: size };
    }
    naive[size] = {
      perState,
      headingReads: ledger.headingReads,
      containerReads: ledger.containerReads,
      expectedHeadingReads: HEADING_IDS.length * size * STATES.length,
      exceedsBudget: ledger.headingReads > BUDGET_GEOMETRY_READS,
    };
    addCheck(
      `朴素实现 ${size} 批 · 两状态定位结果全部正确（正确性没问题）`,
      perState.expanded.passed === size && perState.collapsed.passed === size,
      `折叠前 ${perState.expanded.passed}/${size}，折叠后 ${perState.collapsed.passed}/${size}`,
    );
    addCheck(
      `朴素实现 ${size} 批 · 标题几何读取 ${ledger.headingReads} 次${size === BATCH_SIZE ? '，超过预算 1984（复现题面）' : '，查询增加后进一步超支'}`,
      ledger.headingReads === HEADING_IDS.length * size * STATES.length && ledger.headingReads > 1984,
      `实测=${ledger.headingReads}，理论=${HEADING_IDS.length * size * STATES.length}，预算=1984`,
    );
  }

  // 结束时把 DOM 恢复到展开状态，便于页面后续交互与截图。
  doc.setCollapsed('expanded');

  const verdict = checks.every((c) => c.ok) ? 'PASS' : 'FAIL';
  return {
    verdict,
    generatedAt: new Date().toISOString(),
    budget: {
      limit: BUDGET_GEOMETRY_READS,
      ...budget,
      cachedRectCalls,
      resolveCalls: cachedRuler.resolveCalls,
    },
    batches,
    landmarkProbes,
    fidelityMaxDelta: maxDelta,
    tie: { tops: [tie07, tie08, tie09], exactEqual: tieExactEqual, winner: tieWinner, beforeTie },
    naive,
    checks,
  };
}
