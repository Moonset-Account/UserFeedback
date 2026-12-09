/**
 * perf.mjs — 核心判定与合并写入的真实性能基准（零依赖，合成数据）。
 * 运行：npm run perf
 * 输出各场景的处理耗时、吞吐、经过数与写入数；不设外部服务、不联网。
 */

import {
  CoalescedDragTracker,
  ManualFrameClock,
  createTrackGeometry,
} from '../src/drag-core.js';
import { buildCanonical96, buildBurst } from '../src/scenarios.js';

function bench(name, run, iterations = 5) {
  // 预热一次（JIT / 内联缓存），再取多次中位数，避免把首次编译算作性能结论。
  run();
  const samples = [];
  for (let i = 0; i < iterations; i += 1) {
    const started = performance.now();
    const result = run();
    samples.push({ ms: performance.now() - started, result });
  }
  const sorted = samples.map((s) => s.ms).sort((a, b) => a - b);
  const median = sorted[Math.floor(sorted.length / 2)];
  const last = samples[samples.length - 1].result;
  console.log(
    `  ${name.padEnd(34)} 中位 ${median.toFixed(2).padStart(9)}ms  ` +
      `经过 ${last.crossings}  写入 ${last.writes}  记录 ${last.records}`,
  );
  return { median, ...last };
}

const geometry = createTrackGeometry();
console.log('拖动标记题面 · 性能基准（Node', process.version + '）');
console.log(`  目标数 ${geometry.targets.length}，内容高度 ${geometry.contentHeight}px，` +
  `高度集合 ${Math.min(...geometry.targets.map((t) => t.h))}..${Math.max(...geometry.targets.map((t) => t.h))}px（两两不同）`);
console.log('');

bench('canonical96（3 窗口 × 32 记录）', () => {
  const scenario = buildCanonical96(geometry);
  const clock = new ManualFrameClock();
  const tracker = new CoalescedDragTracker({
    targets: geometry.targets,
    start: scenario.start,
    scheduleFrame: clock.scheduleFrame,
    writePosition: () => {},
  });
  for (const windowRecords of scenario.windows) {
    for (const record of windowRecords) tracker.record(record);
    clock.pump();
  }
  return { crossings: tracker.crossings.length, writes: tracker.writeCount, records: tracker.recordsReceived };
});

bench('burst1000（单窗口 1000 记录）', () => {
  const scenario = buildBurst(geometry, 1000);
  const clock = new ManualFrameClock();
  const tracker = new CoalescedDragTracker({
    targets: geometry.targets,
    start: scenario.start,
    scheduleFrame: clock.scheduleFrame,
    writePosition: () => {},
  });
  for (const record of scenario.windows[0]) tracker.record(record);
  clock.pump();
  return { crossings: tracker.crossings.length, writes: tracker.writeCount, records: tracker.recordsReceived };
});

bench('stress100k（单窗口 100000 记录）', () => {
  const total = 100000;
  const clock = new ManualFrameClock();
  const tracker = new CoalescedDragTracker({
    targets: geometry.targets,
    start: { x: geometry.width / 2, y: 8 },
    scheduleFrame: clock.scheduleFrame,
    writePosition: () => {},
  });
  for (let i = 0; i < total; i += 1) {
    const y = 8 + ((geometry.contentHeight - 16) * i) / (total - 1);
    tracker.record({ x: geometry.width / 2, y });
  }
  clock.pump();
  return { crossings: tracker.crossings.length, writes: tracker.writeCount, records: tracker.recordsReceived };
}, 3);

console.log('');
console.log('结论口径：写入数是“位置写入边界”的调用次数；记录处理与经过判定在 record() 内同步完成，');
console.log('与帧合并解耦 —— 无论多少条记录挤在一个刷新窗口，经过序列都不丢失，写入每窗至多一次。');
