/**
 * core.test.mjs — 核心引擎的真实测试（node:test，零依赖）。
 * 运行：npm test  （等价 node --test test/）
 *
 * 覆盖：
 *  - 几何：32 个目标、高度两两不同、堆叠无缝/缝隙真实；
 *  - 题面主场景：3 窗口 / 96 记录 / 合并写入 3 / 旧实现直写 96 / 序列 T01..T32；
 *  - 边界：缝隙无命中、末落点在缝隙但中途目标全保留、单段跨越 32 目标、
 *    反向、往返重复、空流、单记录、零长线段、调度器只排一次；
 *  - 随机单调流的独立 oracle 校验顺序；固定/旧两条管线序列等价；
 *  - 性能：1000 条突发与 10 万条记录的处理耗时与写入合并。
 */

import { test, describe } from 'node:test';
import assert from 'node:assert/strict';

import {
  CoalescedDragTracker,
  NaiveDragTracker,
  ManualFrameClock,
  createTrackGeometry,
  hitTest,
  pointInRect,
  segmentRectInterval,
  gapCenterY,
  TARGET_COUNT,
  CANONICAL_TOTAL_RECORDS,
} from '../src/drag-core.js';
import {
  buildCanonical96,
  buildTripleSweep96,
  buildGapCrossing,
  buildGapLanding,
  buildJumpSweep,
  buildReverse96,
  buildBackForth,
  buildBurst,
} from '../src/scenarios.js';

const IDS_32 = Array.from({ length: TARGET_COUNT }, (_, i) => `T${String(i + 1).padStart(2, '0')}`);

/** 用 ManualFrameClock 按场景窗口脚本运行两条管线，返回完整运行结果。 */
function runScenario(scenario, geometry = createTrackGeometry()) {
  const clock = new ManualFrameClock();
  const fixedWrites = [];
  const naiveWrites = [];
  const fixed = new CoalescedDragTracker({
    targets: geometry.targets,
    start: scenario.start,
    scheduleFrame: clock.scheduleFrame,
    writePosition: (position, info) => fixedWrites.push({ ...position, frame: info.frame }),
  });
  const naive = new NaiveDragTracker({
    targets: geometry.targets,
    start: scenario.start,
    writePosition: (position) => naiveWrites.push({ ...position }),
  });

  scenario.windows.forEach((records, w) => {
    for (const record of records) {
      fixed.record(record, { window: w });
      naive.record(record, { window: w });
    }
    clock.pump();
  });

  return { geometry, clock, fixed, naive, fixedWrites, naiveWrites };
}

describe('几何：32 个高度不同的目标与真实缝隙', () => {
  const g = createTrackGeometry();

  test('恰好 32 个目标，编号 T01..T32', () => {
    assert.equal(g.targets.length, 32);
    assert.deepEqual(g.targets.map((t) => t.id), IDS_32);
    assert.deepEqual(g.targets.map((t) => t.index), IDS_32.map((_, i) => i));
  });

  test('32 个高度两两不同，且都在合理正像素范围', () => {
    const heights = g.targets.map((t) => t.height);
    assert.equal(new Set(heights).size, 32, '高度必须全部不同');
    assert.ok(Math.min(...heights) >= 20);
    assert.ok(Math.max(...heights) <= 82);
    // 确定性置换覆盖 {20,22,...,82}
    assert.deepEqual(new Set(heights), new Set(Array.from({ length: 32 }, (_, k) => 20 + k * 2)));
  });

  test('目标沿 y 轴堆叠，相邻矩形之间是高度为 gap 的缝隙', () => {
    for (let i = 1; i < g.targets.length; i += 1) {
      const upper = g.targets[i - 1];
      const lower = g.targets[i];
      assert.equal(lower.y, upper.y + upper.h + g.gap);
      assert.equal(lower.y - (upper.y + upper.h), 8);
    }
    const last = g.targets[g.targets.length - 1];
    assert.equal(g.contentHeight, last.y + last.h + g.padBottom);
  });

  test('每一条缝隙的中心命中测试都返回 null（无命中）', () => {
    for (let i = 0; i < g.targets.length - 1; i += 1) {
      const y = gapCenterY(g, i);
      const p = { x: g.width / 2, y };
      assert.equal(hitTest(p, g.targets), null, `缝隙 ${i} 中心应无命中，实际 ${hitTest(p, g.targets)?.id}`);
      assert.equal(pointInRect(p, g.targets[i]), false);
      assert.equal(pointInRect(p, g.targets[i + 1]), false);
    }
  });

  test('边界包含：坐标恰好压在目标上下边缘时算命中', () => {
    const t = g.targets[0];
    assert.equal(hitTest({ x: g.width / 2, y: t.y }, g.targets)?.id, t.id);
    assert.equal(hitTest({ x: g.width / 2, y: t.y + t.h }, g.targets)?.id, t.id);
  });
});

describe('线段-矩形扫掠数学', () => {
  const r = { x: 0, y: 24, w: 300, h: 20 }; // T01（index 0，高 20）

  test('竖直穿过矩形：返回正确参数区间', () => {
    const iv = segmentRectInterval({ x: 150, y: 0 }, { x: 150, y: 100 }, r);
    assert.ok(iv);
    assert.ok(Math.abs(iv.tEnter - 0.24) < 1e-9); // (24-0)/100
    assert.ok(Math.abs(iv.tExit - 0.44) < 1e-9); // (44-0)/100
  });

  test('完全错过矩形返回 null', () => {
    assert.equal(segmentRectInterval({ x: 150, y: 0 }, { x: 150, y: 10 }, r), null);
    assert.equal(segmentRectInterval({ x: -50, y: 34 }, { x: -10, y: 34 }, r), null);
  });

  test('水平穿过矩形', () => {
    const iv = segmentRectInterval({ x: -50, y: 34 }, { x: 350, y: 34 }, r);
    assert.ok(iv);
    assert.ok(Math.abs(iv.tEnter - 0.125) < 1e-9);
    assert.ok(Math.abs(iv.tExit - 0.875) < 1e-9);
  });

  test('零长线段：点在内部返回退化区间，外部返回 null', () => {
    assert.deepEqual(segmentRectInterval({ x: 150, y: 34 }, { x: 150, y: 34 }, r), {
      tEnter: 0,
      tExit: 1,
    });
    assert.equal(segmentRectInterval({ x: 150, y: 10 }, { x: 150, y: 10 }, r), null);
  });
});

describe('题面主场景 canonical96（3 窗口 / 96 记录 / 3 vs 96 写入）', () => {
  const g = createTrackGeometry();
  const scenario = buildCanonical96(g);
  const result = runScenario(scenario, g);

  test('输入结构严格对应题面数字', () => {
    assert.equal(scenario.windows.length, 3);
    assert.deepEqual(scenario.windows.map((w) => w.length), [32, 32, 32]);
    assert.equal(scenario.windows.flat().length, CANONICAL_TOTAL_RECORDS);
    assert.equal(CANONICAL_TOTAL_RECORDS, 96);
  });

  test('合并管线：96 条记录全部处理，位置写入恰好 3 次（每窗一次）', () => {
    assert.equal(result.fixed.recordsReceived, 96);
    assert.equal(result.fixed.frameCount, 3);
    assert.equal(result.fixed.writeCount, 3);
    assert.equal(result.fixedWrites.length, 3);
    assert.equal(result.clock.pumpedWindows, 3);
    // 不变量：写入次数不超过刷新窗口数
    assert.ok(result.fixed.writeCount <= scenario.windows.length);
  });

  test('三次写入的位置就是三个窗口各自的最后一条记录（最后一次落点）', () => {
    scenario.windows.forEach((windowRecords, w) => {
      const last = windowRecords[windowRecords.length - 1];
      assert.ok(Math.abs(result.fixedWrites[w].y - last.y) < 1e-9);
      assert.equal(result.fixedWrites[w].frame, w + 1);
    });
    const landingYs = result.fixedWrites.map((w) => w.y);
    assert.equal(new Set(landingYs).size, 3, '三个窗口应产生三个不同的最终落点');
  });

  test('经过序列完整且有序：T01 → T32，共 32 次', () => {
    const ids = result.fixed.crossings.map((p) => p.targetId);
    assert.deepEqual(ids, IDS_32);
    assert.equal(result.fixed.crossings.length, 32);
    result.fixed.crossings.forEach((pass, i) => {
      assert.equal(pass.seq, i + 1);
      assert.equal(pass.targetIndex, i);
      assert.equal(pass.height, g.targets[i].height);
      assert.ok([0, 1, 2].includes(pass.window));
    });
    // 三个窗口都实际包含经过事件（路径按时间三等分）
    assert.deepEqual(
      [...new Set(result.fixed.crossings.map((p) => p.window))].sort(),
      [0, 1, 2],
    );
  });

  test('旧实现对照：96 条记录 → 96 次位置直写，且经过序列与合并管线完全一致', () => {
    assert.equal(result.naive.recordsReceived, 96);
    assert.equal(result.naive.writeCount, 96);
    assert.equal(result.naiveWrites.length, 96);
    assert.deepEqual(
      result.naive.crossings.map((p) => p.targetId),
      result.fixed.crossings.map((p) => p.targetId),
    );
  });

  test('主场景终点落在底部无命中区，hitId 为 null', () => {
    assert.equal(result.fixed.hitId, null);
    assert.equal(result.naive.hitId, null);
  });
});

describe('边界条件', () => {
  test('空流：0 记录 / 0 写入 / 0 经过 / 无命中', () => {
    const clock = new ManualFrameClock();
    const tracker = new CoalescedDragTracker({
      targets: createTrackGeometry().targets,
      scheduleFrame: clock.scheduleFrame,
      writePosition: () => assert.fail('空流不应写入'),
    });
    clock.pump();
    assert.equal(tracker.recordsReceived, 0);
    assert.equal(tracker.writeCount, 0);
    assert.equal(tracker.crossings.length, 0);
    assert.equal(tracker.hitId, null);
  });

  test('单条记录落在目标内：pump 后恰好 1 次写入、1 次经过', () => {
    const g = createTrackGeometry();
    const clock = new ManualFrameClock();
    let writes = 0;
    const tracker = new CoalescedDragTracker({
      targets: g.targets,
      start: { x: g.width / 2, y: 0 },
      scheduleFrame: clock.scheduleFrame,
      writePosition: () => {
        writes += 1;
      },
    });
    tracker.record({ x: g.width / 2, y: g.targets[5].centerY });
    assert.equal(tracker.writeCount, 0, 'flush 前不应写入');
    clock.pump();
    assert.equal(writes, 1);
    assert.equal(tracker.writeCount, 1);
    assert.deepEqual(tracker.crossings.map((p) => p.targetId), IDS_32.slice(0, 6));
  });

  test('调度合并：同一窗口多条记录只安排一次帧回调，pump 后只写一次', () => {
    const g = createTrackGeometry();
    const queue = [];
    let scheduled = 0;
    const tracker = new CoalescedDragTracker({
      targets: g.targets,
      scheduleFrame: (cb) => {
        scheduled += 1;
        queue.push(cb);
      },
      writePosition: () => {},
    });
    for (let i = 0; i < 10; i += 1) tracker.record({ x: 150, y: 10 + i });
    assert.equal(scheduled, 1);
    queue.shift()?.();
    assert.equal(tracker.writeCount, 1);
    tracker.record({ x: 150, y: 20 });
    assert.equal(scheduled, 2);
    queue.shift()?.();
    assert.equal(tracker.writeCount, 2);
  });

  test('跨缝隙场景：缝隙记录即时返回无命中，T01/T02 顺序保留，整窗只写 1 次', () => {
    const g = createTrackGeometry();
    const scenario = buildGapCrossing(g);
    const clock = new ManualFrameClock();
    const tracker = new CoalescedDragTracker({
      targets: g.targets,
      start: scenario.start,
      scheduleFrame: clock.scheduleFrame,
      writePosition: () => {},
    });
    const [r0, r1, r2] = scenario.windows[0];
    tracker.record(r0);
    assert.equal(tracker.hitId, 'T01');
    tracker.record(r1); // 缝隙中心
    assert.equal(tracker.hitId, null, '跨过缝隙应返回无命中');
    tracker.record(r2);
    assert.equal(tracker.hitId, 'T02');
    clock.pump();
    assert.equal(tracker.writeCount, 1);
    assert.deepEqual(
      tracker.crossings.map((p) => p.targetId),
      ['T01', 'T02'],
    );
    const gapChange = tracker.detector.hitChanges.find((c) => c.to === null);
    assert.ok(gapChange, '应记录一次进入无命中的命中变化');
    assert.equal(gapChange.from, 'T01');
  });

  test('末落点在缝隙：屏上呈现无命中，但中途 T01/T02/T03 全部保留且只写 1 次', () => {
    const g = createTrackGeometry();
    const scenario = buildGapLanding(g);
    const result = runScenario(scenario, g);
    assert.deepEqual(result.fixed.crossings.map((p) => p.targetId), ['T01', 'T02', 'T03']);
    assert.equal(result.fixed.hitId, null, '最后一次落点位于缝隙 → 无命中');
    assert.equal(result.fixed.writeCount, 1);
    assert.equal(result.naive.writeCount, 4);
    assert.ok(Math.abs(result.fixedWrites[0].y - scenario.gapPoints[0].y) < 1e-9);
  });

  test('单段跨越 32 目标：两条记录一个窗口，序列完整、写入仅 1 次', () => {
    const g = createTrackGeometry();
    const scenario = buildJumpSweep(g);
    const result = runScenario(scenario, g);
    assert.deepEqual(result.fixed.crossings.map((p) => p.targetId), IDS_32);
    assert.equal(result.fixed.writeCount, 1);
    assert.equal(result.naive.writeCount, 2);
  });

  test('反向拖动：经过顺序为 T32 → T01，3 窗口写入 3 次', () => {
    const g = createTrackGeometry();
    const scenario = buildReverse96(g);
    const result = runScenario(scenario, g);
    assert.deepEqual(result.fixed.crossings.map((p) => p.targetId), [...IDS_32].reverse());
    assert.equal(result.fixed.writeCount, 3);
    assert.equal(result.naive.writeCount, 96);
  });

  test('往返：重复经过的目标每次都保留（T01,T02,T01）', () => {
    const g = createTrackGeometry();
    const scenario = buildBackForth(g);
    const result = runScenario(scenario, g);
    assert.deepEqual(result.fixed.crossings.map((p) => p.targetId), ['T01', 'T02', 'T01']);
    assert.deepEqual(result.fixed.crossings.map((p) => p.seq), [1, 2, 3]);
    assert.equal(result.fixed.writeCount, 1);
  });

  test('三趟连续扫掠：96 次经过顺序为 下/上/下，写入仍为 3，旧实现 96', () => {
    const g = createTrackGeometry();
    const scenario = buildTripleSweep96(g);
    const result = runScenario(scenario, g);
    const expected = [...IDS_32, ...[...IDS_32].reverse(), ...IDS_32];
    assert.equal(result.fixed.crossings.length, 96);
    assert.deepEqual(result.fixed.crossings.map((p) => p.targetId), expected);
    assert.equal(result.fixed.writeCount, 3);
    assert.equal(result.naive.writeCount, 96);
  });

  test('高频突发：单窗口 1000 条记录 → 32 次经过、1 次写入', () => {
    const g = createTrackGeometry();
    const scenario = buildBurst(g, 1000);
    const result = runScenario(scenario, g);
    assert.equal(result.fixed.recordsReceived, 1000);
    assert.deepEqual(result.fixed.crossings.map((p) => p.targetId), IDS_32);
    assert.equal(result.fixed.writeCount, 1);
    assert.equal(result.naive.writeCount, 1000);
  });
});

describe('随机化性质测试（种子确定性，合成输入）', () => {
  // 独立 oracle：x 恒为轨道中轴、目标为全宽矩形，单调向下路径中，
  // 只有“目标顶边在起点之后、且不超过终点”的目标会被本次观察进入。
  function monotonicDownOracle(g, y0, y1) {
    return g.targets
      .filter((t) => t.y > y0 + 1e-9 && t.y <= y1 + 1e-9)
      .map((t) => t.id);
  }

  function mulberry32(seed) {
    return function random() {
      seed |= 0;
      seed = (seed + 0x6d2b79f5) | 0;
      let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  for (const seed of [101, 202, 303]) {
    test(`种子 ${seed}：随机单调流的经过顺序与独立 oracle 一致，写入数=窗口数`, () => {
      const g = createTrackGeometry();
      const rand = mulberry32(seed);
      const y0 = 2 + rand() * 120;
      const y1 = g.contentHeight - 2 - rand() * 120;
      const count = 2 + Math.floor(rand() * 60);
      const fractions = Array.from({ length: count - 2 }, () => rand()).sort((a, b) => a - b);
      const ys = [y0, ...fractions.map((f) => y0 + (y1 - y0) * f), y1];
      const allRecords = ys.map((y) => ({ x: g.width / 2, y }));

      const windowCount = 1 + Math.floor(rand() * 4);
      const cuts = Array.from({ length: windowCount - 1 }, () => 1 + Math.floor(rand() * (count - 1)))
        .sort((a, b) => a - b);
      const windows = [];
      let prev = 0;
      for (const cut of [...cuts, count]) {
        windows.push(allRecords.slice(prev, cut));
        prev = cut;
      }

      const clock = new ManualFrameClock();
      const tracker = new CoalescedDragTracker({
        targets: g.targets,
        start: { x: g.width / 2, y: y0 },
        scheduleFrame: clock.scheduleFrame,
        writePosition: () => {},
      });
      windows.forEach((w, wi) => {
        for (const r of w) tracker.record(r, { window: wi });
        clock.pump();
      });

      assert.equal(tracker.writeCount, windows.length);
      assert.deepEqual(
        tracker.crossings.map((p) => p.targetId),
        monotonicDownOracle(g, y0, y1),
      );
    });
  }

  test('随机非单调流：任意输入下写入数不超过窗口数，且两管线序列一致、编号合法', () => {
    const g = createTrackGeometry();
    const rand = mulberry32(404);
    for (let trial = 0; trial < 50; trial += 1) {
      const windowCount = 1 + Math.floor(rand() * 5);
      const windows = [];
      for (let w = 0; w < windowCount; w += 1) {
        const n = 1 + Math.floor(rand() * 25);
        const records = Array.from({ length: n }, () => ({
          x: g.width / 2,
          y: rand() * g.contentHeight,
        }));
        windows.push(records);
      }
      const result = runScenario({ windows, start: { x: g.width / 2, y: 0 } }, g);
      assert.ok(result.fixed.writeCount <= windowCount);
      assert.equal(result.fixed.writeCount, windowCount); // 每窗非空且都 pump
      const ids = result.fixed.crossings.map((p) => p.targetId);
      for (const id of ids) assert.ok(IDS_32.includes(id));
      assert.deepEqual(
        ids,
        result.naive.crossings.map((p) => p.targetId),
        `trial ${trial} 合并与旧管线序列必须一致`,
      );
    }
  });
});

describe('性能（前端功能验证附带的真实性能测量）', () => {
  test('1000 条突发记录处理耗时应在宽裕预算内', () => {
    const g = createTrackGeometry();
    const scenario = buildBurst(g, 1000);
    const clock = new ManualFrameClock();
    const tracker = new CoalescedDragTracker({
      targets: g.targets,
      start: scenario.start,
      scheduleFrame: clock.scheduleFrame,
      writePosition: () => {},
    });
    const started = performance.now();
    for (const r of scenario.windows[0]) tracker.record(r);
    clock.pump();
    const elapsed = performance.now() - started;
    console.log(`[perf] 1000 条记录 + 32 目标扫掠：${elapsed.toFixed(2)}ms，写入 ${tracker.writeCount} 次`);
    assert.equal(tracker.crossings.length, 32);
    assert.ok(elapsed < 500, `1000 条处理耗时 ${elapsed.toFixed(1)}ms 超过 500ms 预算`);
  });

  test('100000 条记录吞吐：核心判定不随渲染合并丢目标，耗时在宽裕预算内', () => {
    const g = createTrackGeometry();
    const total = 100000;
    const clock = new ManualFrameClock();
    const tracker = new CoalescedDragTracker({
      targets: g.targets,
      start: { x: g.width / 2, y: 8 },
      scheduleFrame: clock.scheduleFrame,
      writePosition: () => {},
    });
    const started = performance.now();
    for (let i = 0; i < total; i += 1) {
      const y = 8 + ((g.contentHeight - 16) * i) / (total - 1);
      tracker.record({ x: g.width / 2, y });
      if (i === total - 1) clock.pump();
    }
    const elapsed = performance.now() - started;
    const throughput = Math.round(total / (elapsed / 1000));
    console.log(`[perf] 100000 条记录：${elapsed.toFixed(1)}ms（约 ${throughput} 条/秒），经过 ${tracker.crossings.length} 次，写入 ${tracker.writeCount} 次`);
    assert.deepEqual(tracker.crossings.map((p) => p.targetId), IDS_32);
    assert.equal(tracker.writeCount, 1);
    assert.ok(elapsed < 5000, `10 万条处理耗时 ${elapsed.toFixed(1)}ms 超过 5000ms 预算`);
  });
});
