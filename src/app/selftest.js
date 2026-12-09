// 浏览器内自检：在真实页面运行环境中复验核心不变量。
// Node 侧的 test/*.test.mjs 是更完整的套件；这里保证“浏览器入口”本身可核验。

import { plan, SCENARIOS, JIA_SOURCE, YI_SOURCE } from '../core/fixture-plan.js';
import { parseSourceMap } from '../core/sourcemap.js';
import { resolveFrame, buggyBorrowLookup, parseStackFrames } from '../core/resolver.js';
import { SourceStore, ReadLedger } from '../core/source-store.js';
import { runTicket, STANDARD_TICKETS } from '../core/diagnostics.js';

const COLUMN_CHECKS = [
  [0, 'no-original'], [141, 'no-original'], [142, 'no-original'], [159, 'no-original'],
  [160, 'original:jia.js:3'], [170, 'original:jia.js:3'], [192, 'original:jia.js:3'],
  [193, 'no-original'], [194, 'no-original'], [210, 'no-original'],
  [211, 'original:yi.js:3'], [220, 'original:yi.js:3'], [243, 'original:yi.js:3'],
  [244, 'no-original'], [245, 'no-original'], [262, 'no-original'],
  [263, 'original:jia.js:4'], [272, 'original:jia.js:4'], [295, 'original:jia.js:4'],
  [296, 'no-original'], [297, 'no-original'], [313, 'no-original'],
  [314, 'original:yi.js:4'], [331, 'original:yi.js:4'], [350, 'original:yi.js:4'],
  [351, 'no-original'], [352, 'no-original'], [373, 'no-original'], [403, 'no-original'],
  [404, 'no-original'], [546, 'no-original'], [9999, 'no-original'],
];

export async function runBrowserSelfTests({ mapJson, workerStacks = null }) {
  const checks = [];
  const add = (name, ok, detail = '', skipped = false) =>
    checks.push({ name, ok: !!ok, detail: String(detail), skipped });

  const p = plan();

  add('甲/乙原稿单元各 128 字节',
    new TextEncoder().encode(JIA_SOURCE).length === 128 &&
    new TextEncoder().encode(YI_SOURCE).length === 128,
    `jia=${new TextEncoder().encode(JIA_SOURCE).length}B yi=${new TextEncoder().encode(YI_SOURCE).length}B`);

  add('页面 fetch 到的 bundle.js.map 与计划 mappings 逐字符一致',
    mapJson && mapJson.mappings === p.mappings,
    mapJson ? `mappings 长度 ${mapJson.mappings.length}` : 'map 未加载');

  let sm = null;
  try {
    sm = parseSourceMap(mapJson);
    add('SourceMap v3 解析出 15 segment / 11 无原稿',
      sm.segments.length === 15 && sm.segments.filter((s) => s.originKind === 'no-original').length === 11,
      `segments=${sm?.segments.length}`);
  } catch (error) {
    add('SourceMap 解析', false, error.message);
  }

  if (sm) {
    let columnFailures = 0;
    for (const [col, expected] of COLUMN_CHECKS) {
      const r = resolveFrame(sm, 1, col);
      if (expected === 'no-original') {
        if (r.status !== 'no-original') columnFailures += 1;
      } else {
        const [expectedStatus, expectedSource, expectedLine] = expected.split(':');
        if (r.status !== expectedStatus || r.source !== expectedSource ||
          r.sourceLine !== Number(expectedLine)) {
          columnFailures += 1;
        }
      }
    }
    add(`边界列矩阵 ${COLUMN_CHECKS.length} 列全部正确`, columnFailures === 0,
      columnFailures === 0 ? '起点/内部/末列/边界均符合区间语义' : `${columnFailures} 列不符`);

    const wrongGuard = buggyBorrowLookup(sm, 1, 373);
    const correctGuard = resolveFrame(sm, 1, 373);
    add('回归：包装守卫列 373 正确判无原稿，旧逻辑借到 yi.js:4',
      correctGuard.status === 'no-original' && wrongGuard.source === 'yi.js' && wrongGuard.sourceLine === 4,
      `正确=${correctGuard.status}；旧逻辑=${wrongGuard.source}:${wrongGuard.sourceLine}`);

    const wrongMid = buggyBorrowLookup(sm, 1, 193);
    add('回归：夹在甲 L3 后的包装列 193，旧逻辑借 jia.js:3',
      wrongMid.source === 'jia.js' && wrongMid.sourceLine === 3,
      `旧逻辑=${wrongMid.source}:${wrongMid.sourceLine}`);
  }

  // T1：包装段工单，加载器若被调用即失败。
  try {
    const ledger1 = new ReadLedger();
    const store1 = new SourceStore({
      ledger: ledger1,
      load: async () => { throw new Error('T1 不应读取原稿正文'); },
    });
    const t1 = await runTicket(STANDARD_TICKETS.WRAPPER_ONLY, {
      sourceMap: sm, store: store1, includeInternalDetails: true, budgetBytes: 0,
      minimizationConstraints: STANDARD_TICKETS.WRAPPER_ONLY.minimizationConstraints,
    });
    add('T1 仅包装工单：3 张无原稿卡 + 0 字节读取 + 约束通过',
      t1.results.every((r) => r.card.cardKind === 'no-original') &&
      t1.ledger.totalBytes === 0 && t1.minimization.ok && t1.budgetError === null,
      `读取 ${t1.ledger.totalBytes}B；checks=${t1.minimization.checks.filter((c) => !c.ok).map((c) => c.id).join(',') || '全部通过'}`);
  } catch (error) {
    add('T1 工单核验', false, error.message);
  }

  // T2：夹包装、实涉甲；用计划正文加载器（等价于 data/jia.js 内容）。
  try {
    const ledger2 = new ReadLedger();
    const texts = { 'jia.js': JIA_SOURCE, 'yi.js': YI_SOURCE };
    const store2 = new SourceStore({ ledger: ledger2, load: async (src) => texts[src] });
    const t2 = await runTicket(STANDARD_TICKETS.JIA_BRACKETED_BY_WRAPPER, {
      sourceMap: sm, store: store2, includeInternalDetails: true, budgetBytes: 128,
      minimizationConstraints: STANDARD_TICKETS.JIA_BRACKETED_BY_WRAPPER.minimizationConstraints,
    });
    const jiaCards = t2.results.filter((r) => r.card.cardKind === 'original');
    add('T2 夹包装批次：仅读 jia.js 128B、yi 零读取、两张甲卡落 L3/L4 且带摘录',
      t2.ledger.totalBytes === 128 &&
      t2.ledger.bySource['yi.js'] === undefined &&
      ledger2.bytesFor('yi.js') === 0 &&
      jiaCards.length === 2 &&
      jiaCards[0].card.originalLocation.text === 'jia.js:3' &&
      jiaCards[1].card.originalLocation.text === 'jia.js:4' &&
      /JIA_NEG/.test(jiaCards[0].card.snippet?.text ?? '') &&
      /JIA_ZERO/.test(jiaCards[1].card.snippet?.text ?? '') &&
      t2.minimization.ok && t2.budgetError === null,
      `账本=${JSON.stringify(t2.ledger.bySource)}；总量=${t2.ledger.totalBytes}B`);
  } catch (error) {
    add('T2 批次核验', false, error.message);
  }

  // 浏览器 Worker 真实执行堆栈（可选但强烈期望）。
  if (workerStacks && workerStacks.length === SCENARIOS.length && sm) {
    let okCount = 0;
    const details = [];
    for (const scenario of SCENARIOS) {
      const item = workerStacks.find((w) => w.name === scenario.name);
      const frames = item ? parseStackFrames(item.stack, 'bundle.js') : [];
      const top = frames[0];
      if (!top) { details.push(`${scenario.name}:无堆栈`); continue; }
      const r = resolveFrame(sm, top.line, top.column);
      const ok = scenario.expect.status === 'no-original'
        ? r.status === 'no-original'
        : r.status === 'original' && r.source === scenario.expect.source && r.sourceLine === scenario.expect.sourceLine;
      if (ok) okCount += 1;
      details.push(`${scenario.name}:${r.status}${r.source ? ` ${r.source}:${r.sourceLine}` : ''}@${top.column}`);
    }
    add('Worker 真实 V8 堆栈顶帧归因（5 场景）', okCount === SCENARIOS.length,
      okCount === SCENARIOS.length ? '5/5 正确' : `${okCount}/5；${details.join(' | ')}`);
  } else {
    add('Worker 真实 V8 堆栈归因', false, 'Worker 结果不可用（HTTP 环境下应可用）', true);
  }

  const failed = checks.filter((c) => !c.ok && !c.skipped);
  const passed = checks.filter((c) => c.ok).length;
  const skipped = checks.filter((c) => c.skipped).length;
  return { checks, passed, failed: failed.length, skipped };
}
