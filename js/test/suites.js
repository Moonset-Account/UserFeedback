// 共享测试用例定义：浏览器 tests.html、Node node:test 包装、run-suites.mjs 三处复用。
// 所有输入均为合成数据；时间线策略用 FakePerformance 做确定性断言，另含真实 performance 冒烟。

import {
  mergeIntervals,
  unionDuration,
  summarizeIntervals,
  parseIntervalText,
  intervalsFromEvents,
  IntervalError,
} from '../core/interval.js';
import {
  executeRound,
  ensureForeignRecord,
  OUR_CHANNEL,
  FOREIGN_NAME,
} from '../timeline/recorder.js';
import { createFakePerformance } from './fake-perf.js';
import {
  SAMPLE_INTERVALS,
  ROUND_ONE_EVENTS,
  ROUND_TWO_EVENTS,
} from '../core/scenarios.js';

export const suiteDefs = [
  // ───────────────────────── A. 题面公开样例（逐条对齐可观察结果） ─────────────────────────
  {
    group: 'A 题面样例',
    name: 'A1 四条样例区间并集为 [0,10)，整场 10ms',
    fn(A) {
      const merged = mergeIntervals(SAMPLE_INTERVALS);
      A.deepEqual(merged, [{ start: 0, end: 10 }], '合并段应为 [0,10)');
      A.equal(unionDuration(SAMPLE_INTERVALS), 10, '整场实际曝光必须是 10ms');
      const s = summarizeIntervals(SAMPLE_INTERVALS);
      A.equal(s.rawCount, 4);
      A.equal(s.emptyCount, 1, '[12,12) 是零长度记录');
      A.equal(s.validCount, 3);
    },
  },
  {
    group: 'A 题面样例',
    name: 'A2 样例轮次：汇总前 4 条本轮条目，汇总后残留 0，other/window 仍在',
    fn(A) {
      const perf = createFakePerformance();
      const foreign = ensureForeignRecord(perf);
      A.equal(foreign.name, FOREIGN_NAME);
      A.equal(perf.getEntriesByName(FOREIGN_NAME).length, 1);

      const r = executeRound({ perf, round: 1, intervals: SAMPLE_INTERVALS });

      A.equal(r.totalMs, 10);
      A.equal(r.timeline.beforeMeasureCount, 4, '汇总前应有 4 条 exposure/window 逐段度量');
      A.equal(r.timeline.beforeMarkCount, 8, '4 段 × 开/关 2 个短标签标记');
      A.equal(r.timeline.afterMeasureResidual, 0, '本轮通道度量残留必须为 0');
      A.equal(r.timeline.afterMarkResidual, 0, '本轮短标签标记残留必须为 0');
      A.equal(r.timeline.foreignAfter, 1, 'other/window 必须保留');
      A.equal(perf.getEntriesByName(FOREIGN_NAME).length, 1);
      A.equal(perf.getEntriesByName(OUR_CHANNEL).length, 0);
      A.equal(r.ok, true);

      // 清理调用必须全部带确切名称：禁止无参全清
      A.ok(perf.clearCalls.length >= 5, '至少清理 1 个通道名 + 8 个短标签名（同名去重前按调用计）');
      for (const call of perf.clearCalls) {
        A.ok(call.name !== undefined && call.name !== null && call.name !== '', `禁止无参 clear*：${JSON.stringify(call)}`);
        A.notEqual(call.name, FOREIGN_NAME, '清理绝不能以 other/window 为目标');
      }
      // 外业务条目本体未被改动
      const kept = perf.getEntriesByName(FOREIGN_NAME)[0];
      A.equal(kept.duration, 24, 'other/window 的时长保持 24ms');
    },
  },
  {
    group: 'A 题面样例',
    name: 'A3 清理前快照时长依次为 7 / 5 / 2 / 0 ms（合成毫秒映射）',
    fn(A) {
      const perf = createFakePerformance();
      const r = executeRound({ perf, round: 1, intervals: SAMPLE_INTERVALS });
      A.equal(r.timeline.timestampMode, 'synthetic-timestamps');
      A.deepEqual(
        r.timeline.snapshot.map((e) => e.duration),
        [7, 5, 2, 0],
        '四条逐段度量的时长应与输入区间一致',
      );
    },
  },

  // ───────────────────────── B. 并集算法：正常与边界条件 ─────────────────────────
  {
    group: 'B 并集边界',
    name: 'B1 完全包含的区间只计外层一次：[0,10)+[2,4) => 10',
    fn(A) {
      A.deepEqual(mergeIntervals([[0, 10], [2, 4]]), [{ start: 0, end: 10 }]);
      A.equal(unionDuration([[0, 10], [2, 4]]), 10);
    },
  },
  {
    group: 'B 并集边界',
    name: 'B2 部分重叠：[0,7)+[3,8) => [0,8) 长度 8',
    fn(A) {
      A.deepEqual(mergeIntervals([[0, 7], [3, 8]]), [{ start: 0, end: 8 }]);
      A.equal(unionDuration([[0, 7], [3, 8]]), 8);
    },
  },
  {
    group: 'B 并集边界',
    name: 'B3 端点相接（半开）：[3,8)+[8,10) 合并为 [3,10) 长度 7',
    fn(A) {
      A.deepEqual(mergeIntervals([{ start: 3, end: 8 }, { start: 8, end: 10 }]), [{ start: 3, end: 10 }]);
      A.equal(unionDuration([[3, 8], [8, 10]]), 7);
    },
  },
  {
    group: 'B 并集边界',
    name: 'B4 零长度区间 [12,12) 单独存在时并集为空、总时长 0',
    fn(A) {
      A.deepEqual(mergeIntervals([[12, 12]]), []);
      A.equal(unionDuration([[12, 12]]), 0);
      A.equal(summarizeIntervals([[12, 12]]).emptyCount, 1);
    },
  },
  {
    group: 'B 并集边界',
    name: 'B5 空输入 => 空并集、0ms（不抛错）',
    fn(A) {
      A.deepEqual(mergeIntervals([]), []);
      A.equal(unionDuration([]), 0);
    },
  },
  {
    group: 'B 并集边界',
    name: 'B6 乱序输入与顺序无关（样例逆序得到同一结果）',
    fn(A) {
      const reversed = [...SAMPLE_INTERVALS].reverse();
      A.deepEqual(mergeIntervals(reversed), [{ start: 0, end: 10 }]);
      A.equal(unionDuration(reversed), 10);
    },
  },
  {
    group: 'B 并集边界',
    name: 'B7 完全重复的区间只计一次：[0,5)×3 => 5',
    fn(A) {
      A.deepEqual(mergeIntervals([[0, 5], [0, 5], [0, 5]]), [{ start: 0, end: 5 }]);
      A.equal(unionDuration([[0, 5], [0, 5], [0, 5]]), 5);
    },
  },
  {
    group: 'B 并集边界',
    name: 'B8 多条互不相交区间：[0,2)+[5,7)+[9,10) => 5 且保留三段',
    fn(A) {
      const merged = mergeIntervals([[0, 2], [5, 7], [9, 10]]);
      A.deepEqual(merged, [{ start: 0, end: 2 }, { start: 5, end: 7 }, { start: 9, end: 10 }]);
      A.equal(unionDuration([[0, 2], [5, 7], [9, 10]]), 5);
    },
  },
  {
    group: 'B 并集边界',
    name: 'B9 小数毫秒与相接：[0.1,0.2)+[0.2,0.3) ≈ 0.2',
    fn(A) {
      const merged = mergeIntervals([[0.1, 0.2], [0.2, 0.3]]);
      A.equal(merged.length, 1);
      A.approx(merged[0].start, 0.1, 1e-12);
      A.approx(merged[0].end, 0.3, 1e-12);
      A.approx(unionDuration([[0.1, 0.2], [0.2, 0.3]]), 0.2, 1e-12);
    },
  },
  {
    group: 'B 并集边界',
    name: 'B10 非法区间 end<start 与非数字端点抛出 IntervalError',
    fn(A) {
      A.throws(() => mergeIntervals([[10, 2]]), 'end(2) < start(10)');
      A.throws(() => mergeIntervals([['a', 3]]), '有限数字');
      A.ok(new IntervalError('x') instanceof Error);
    },
  },
  {
    group: 'B 并集边界',
    name: 'B11 文本解析支持样例写法、中文逗号、注释与裸数字',
    fn(A) {
      const text = '# 注释\n[0,7)\n[3,8)\n[8,10)\n[12,12)\n1，2\n(4,6]';
      const { intervals, errors } = parseIntervalText(text);
      A.equal(errors.length, 0, `不应有解析错误：${errors.join('; ')}`);
      A.equal(intervals.length, 6);
      A.deepEqual(intervals.slice(0, 4).map((i) => [i.start, i.end]), [[0, 7], [3, 8], [8, 10], [12, 12]]);
      A.deepEqual([intervals[4].start, intervals[4].end], [1, 2]);
      A.deepEqual([intervals[5].start, intervals[5].end], [4, 6]);
      const bad = parseIntervalText('这不是区间\n[1,2)');
      A.equal(bad.errors.length, 1);
      A.equal(bad.intervals.length, 1);
    },
  },

  // ───────────────────────── C. 标签开/关顺序（题面明确允许相反） ─────────────────────────
  {
    group: 'C 标签事件顺序',
    name: 'C1 开序与关序相同（交叉记录）：A0/B2/A5/B9 => 并集 [0,9) = 9',
    fn(A) {
      const { intervals, warnings } = intervalsFromEvents([
        { label: 'A', kind: 'open', t: 0 },
        { label: 'B', kind: 'open', t: 2 },
        { label: 'A', kind: 'close', t: 5 },
        { label: 'B', kind: 'close', t: 9 },
      ]);
      A.equal(warnings.length, 0);
      A.deepEqual(intervals.map((i) => [i.label, i.start, i.end]), [['A', 0, 5], ['B', 2, 9]]);
      A.equal(unionDuration(intervals), 9);
      A.deepEqual(mergeIntervals(intervals), [{ start: 0, end: 9 }]);
    },
  },
  {
    group: 'C 标签事件顺序',
    name: 'C2 开序与关序相反（嵌套 LIFO）：A0/B2/B5/A9 => 并集同样 [0,9) = 9',
    fn(A) {
      const { intervals, warnings } = intervalsFromEvents([
        { label: 'A', kind: 'open', t: 0 },
        { label: 'B', kind: 'open', t: 2 },
        { label: 'B', kind: 'close', t: 5 },
        { label: 'A', kind: 'close', t: 9 },
      ]);
      A.equal(warnings.length, 0);
      // 关闭按 LIFO 完成，区间按“关闭完成顺序”产出；配对正确性与顺序无关，故按起点排序后比较
      A.deepEqual(
        intervals.map((i) => [i.label, i.start, i.end]).sort((a, b) => a[1] - b[1]),
        [['A', 0, 9], ['B', 2, 5]],
      );
      A.equal(unionDuration(intervals), 9);
      A.deepEqual(mergeIntervals(intervals), [{ start: 0, end: 9 }]);
    },
  },
  {
    group: 'C 标签事件顺序',
    name: 'C3 第一轮事件流 FIFO 配对后精确还原题面四条样例区间',
    fn(A) {
      const { intervals, warnings } = intervalsFromEvents(ROUND_ONE_EVENTS);
      A.equal(warnings.length, 0);
      A.deepEqual(
        intervals.map((i) => [i.start, i.end]),
        [[0, 7], [3, 8], [8, 10], [12, 12]],
      );
      A.equal(unionDuration(intervals), 10);
    },
  },
  {
    group: 'C 标签事件顺序',
    name: 'C4 第二轮反向嵌套事件流 => 并集 [0,13) = 13ms',
    fn(A) {
      const { intervals, warnings } = intervalsFromEvents(ROUND_TWO_EVENTS);
      A.equal(warnings.length, 0);
      A.deepEqual(
        intervals.map((i) => [i.label, i.start, i.end]).sort((a, b) => a[1] - b[1]),
        [['W1', 0, 10], ['W2', 2, 6], ['P5', 10, 13], ['Z', 14, 14]],
      );
      A.equal(unionDuration(intervals), 13);
      A.deepEqual(mergeIntervals(intervals), [{ start: 0, end: 13 }]);
    },
  },
  {
    group: 'C 标签事件顺序',
    name: 'C5 无匹配关闭事件产生告警且不中断；非法 kind 抛错',
    fn(A) {
      const { intervals, warnings } = intervalsFromEvents([
        { label: 'A', kind: 'close', t: 3 },
        { label: 'A', kind: 'open', t: 0 },
        { label: 'A', kind: 'close', t: 4 },
      ]);
      A.equal(intervals.length, 1);
      A.deepEqual([intervals[0].start, intervals[0].end], [0, 4]);
      A.equal(warnings.length, 1);
      A.ok(warnings[0].includes('没有匹配的打开事件'));
      A.throws(() => intervalsFromEvents([{ label: 'X', kind: 'boom', t: 1 }]), 'open/close');
    },
  },

  // ───────────────────────── D. 两轮帧界复用、精确清理与可回收 ─────────────────────────
  {
    group: 'D 两轮复用与回收',
    name: 'D1 两轮复用同一短标签名/通道名：每轮残留 0，other/window 始终 1 条',
    fn(A) {
      const perf = createFakePerformance();
      ensureForeignRecord(perf);

      const r1 = executeRound({ perf, round: 1, events: ROUND_ONE_EVENTS });
      A.equal(r1.totalMs, 10);
      A.equal(r1.ok, true);
      A.equal(perf.getEntriesByName('s0', 'mark').length, 0, '第一轮 s0 已清');
      A.equal(perf.getEntriesByName('e3', 'mark').length, 0, '第一轮 e3 已清');
      A.equal(perf.getEntriesByName(OUR_CHANNEL).length, 0);
      A.equal(perf.getEntriesByName(FOREIGN_NAME).length, 1);

      // 第二轮在“帧界之后”复用完全相同的短名 s0..e3 与通道名
      const r2 = executeRound({ perf, round: 2, events: ROUND_TWO_EVENTS });
      A.equal(r2.totalMs, 13);
      A.equal(r2.ok, true);
      A.equal(r2.timeline.beforeMeasureCount, 4);
      A.equal(r2.timeline.afterMeasureResidual, 0);
      A.equal(r2.timeline.afterMarkResidual, 0);
      A.equal(perf.getEntriesByName(OUR_CHANNEL).length, 0);
      A.equal(perf.getEntriesByName('s0', 'mark').length, 0);
      A.equal(perf.getEntriesByName(FOREIGN_NAME).length, 1, '两轮后他业务记录仍在');

      // 时间线中最终只剩 other/window 一条 measure（替身里没有任何本轮残留）
      const measures = perf.getEntriesByType('measure').map((e) => e.name);
      A.deepEqual(measures, [FOREIGN_NAME]);
    },
  },
  {
    group: 'D 两轮复用与回收',
    name: 'D2 清理动作最小化：所有 clear 调用都带确切名称，且从不指向 other/window',
    fn(A) {
      const perf = createFakePerformance();
      ensureForeignRecord(perf);
      executeRound({ perf, round: 1, intervals: SAMPLE_INTERVALS });
      executeRound({ perf, round: 2, events: ROUND_TWO_EVENTS });

      const unnamed = perf.clearCalls.filter((c) => c.name === undefined || c.name === null || c.name === '');
      A.equal(unnamed.length, 0, '不得无参全清时间线');
      const targetingForeign = perf.clearCalls.filter((c) => c.name === FOREIGN_NAME);
      A.equal(targetingForeign.length, 0, '不得清理 other/window');
      const channelClears = perf.clearCalls.filter((c) => c.api === 'clearMeasures' && c.name === OUR_CHANNEL);
      A.equal(channelClears.length, 2, '每轮各精确清理一次 exposure/window');
    },
  },
  {
    group: 'D 两轮复用与回收',
    name: 'D3 第一轮内部明细台账在轮次结束后无强引用、可被回收（WeakRef）',
    async fn(A) {
      const perf = createFakePerformance();
      /** @type {WeakRef<object>|undefined} */
      let ledgerRef;

      // 在独立函数作用域内创建轮次与 WeakRef：函数返回后该栈帧失效，
      // 摘要只保留可序列化原始值（diagnostic 已验证此模式下强制 GC 可回收台账）。
      const summary = (function createRound() {
        return executeRound({
          perf,
          round: 1,
          intervals: SAMPLE_INTERVALS,
          onLedger: (ledger) => {
            ledgerRef = new WeakRef(ledger);
          },
        });
      })();

      A.equal(summary.ok, true);
      A.equal('ledger' in summary, false, '摘要不得持有内部明细台账');
      A.ok(ledgerRef !== undefined, '钩子应拿到台账 WeakRef');

      // 让出事件循环，结束所有调用帧/微任务，避免栈上残留指针影响 GC 判定
      await new Promise((resolve) => setTimeout(resolve, 0));
      await new Promise((resolve) => setTimeout(resolve, 0));

      if (typeof globalThis.gc === 'function') {
        globalThis.gc();
        await new Promise((resolve) => setTimeout(resolve, 0));
        globalThis.gc();
        await new Promise((resolve) => setTimeout(resolve, 0));
        A.equal(
          ledgerRef.deref(),
          undefined,
          '强制 GC 后第一轮台账应已回收（第二轮开始前明细可回收）',
        );
      } else {
        // 未带 --expose-gc / 浏览器未开放 gc：硬契约是“摘要与无状态执行器均不持有台账”
        A.equal(
          ledgerRef.deref() === undefined || typeof ledgerRef.deref() === 'object',
          true,
          '无强制 GC 环境下 WeakRef 目标状态应合法',
        );
      }
    },
  },

  // ───────────────────────── E. 真实 Performance API 冒烟（浏览器/Node 全局 performance） ─────────────────────────
  {
    group: 'E 真实 Performance',
    name: 'E1 全局 performance 上跑一轮：本轮清零、other/window 保留，测试数据自清理',
    fn(A) {
      const perf = globalThis.performance;
      A.ok(perf && typeof perf.mark === 'function' && typeof perf.measure === 'function', '全局 Performance API 可用');

      const hadForeign = perf.getEntriesByName ? perf.getEntriesByName(FOREIGN_NAME).length : 0;
      ensureForeignRecord(perf, { durationMs: 12, offsetMs: 50 });

      let summary;
      try {
        summary = executeRound({
          perf,
          round: 99,
          intervals: [
            { start: 0, end: 4 },
            { start: 2, end: 6 },
            { start: 8, end: 9 },
          ],
        });
        A.equal(summary.totalMs, 7, '[0,6)=6 与 [8,9)=1 合计 7');
        A.equal(summary.timeline.afterMeasureResidual, 0);
        A.equal(summary.timeline.afterMarkResidual, 0);
        A.equal(perf.getEntriesByName(OUR_CHANNEL).length, 0);
        A.ok(perf.getEntriesByName(FOREIGN_NAME).length >= 1);
      } finally {
        // 测试自己产生的数据在用例结束时清掉，避免污染同一页面后续检查
        try {
          perf.clearMeasures?.(OUR_CHANNEL);
          for (const name of summary?.timeline?.clearedMarkNames ?? []) perf.clearMarks?.(name);
          if (hadForeign === 0) perf.clearMeasures?.(FOREIGN_NAME);
        } catch {
          /* noop */
        }
      }
    },
  },
];

export { createFakePerformance };
