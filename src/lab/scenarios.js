// 场景编排：把“合成帧源 + 可编排解码器 + FrameReader”组装成实验台，
// 并运行题面的两个验收场景与朴素基线对照。UI 与浏览器集成测试共用本文件，
// 因此页面上点击按钮执行的路径与自动化测试执行的路径完全一致。

import { BitmapRegistry } from '../core/bitmap-registry.js';
import { FrameReader } from '../core/frame-reader.js';
import { NaiveFrameReader } from './naive-reader.js';
import { ScheduledFrameDecoder } from '../decoders/scheduled-decoder.js';
import { createSyntheticFrameSet } from '../frames/synthetic-frames.js';
import { colorsClose, samplePoints } from '../frames/color.js';

export const SCENARIO_32 = 'sweep-32-timed-late';
export const SCENARIO_45_REVERSE = 'reverse-45';

export async function createLab(options = {}) {
  const {
    canvas,
    count = 32,
    width,
    height,
    policy,
    registry,
    readerClass = FrameReader,
    onEvent,
    label,
  } = options;
  if (!canvas) throw new Error('createLab 需要 canvas');

  const frameWidth = width || canvas.width || 240;
  const frameHeight = height || canvas.height || 160;
  const frames = await createSyntheticFrameSet(count, {
    width: frameWidth,
    height: frameHeight,
  });
  const reg = registry || new BitmapRegistry({ label: label || `lab-${count}` });
  const decoder = new ScheduledFrameDecoder({
    frames,
    registry: reg,
    policy:
      policy || { kind: 'timed', seed: 49568, minDelay: 20, maxDelay: 120 },
  });
  const reader = new readerClass({
    canvas,
    decoder,
    registry: reg,
    frameCount: count,
    onEvent,
  });

  return {
    canvas,
    count,
    frames,
    registry: reg,
    decoder,
    reader,
    async dispose() {
      if (typeof reader.dispose === 'function') reader.dispose();
      await decoder.cancelTimers();
      for (const frame of frames) {
        try {
          URL.revokeObjectURL(frame.url);
        } catch {
          // 忽略重复释放
        }
      }
    },
  };
}

/** 在同一个同步突发中连续定位 count 个帧号（不等待解码）。 */
export function burstNavigate(reader, count) {
  const promises = [];
  for (let i = 0; i < count; i += 1) {
    promises.push(Promise.resolve(reader.goto(i)));
  }
  return promises;
}

export function sampleCanvasHexes(canvas) {
  const ctx = canvas.getContext('2d');
  const points = samplePoints(canvas.width || 240, canvas.height || 160);
  return points.map(([x, y]) => {
    const data = ctx.getImageData(x, y, 1, 1).data;
    return { x, y, hex: rgbToHexSafe(data[0], data[1], data[2]) };
  });
}

function rgbToHexSafe(r, g, b) {
  return (
    '#' +
    [r, g, b]
      .map((v) => Math.round(v).toString(16).padStart(2, '0'))
      .join('')
  );
}

export function arraysEqual(a, b) {
  return a.length === b.length && a.every((v, i) => v === b[i]);
}

export function reverseRange(n) {
  return Array.from({ length: n }, (_, i) => n - 1 - i);
}

/**
 * 汇总一个实验台的核验报告：画布像素颜色、最终定位、账本峰值 / 终值、
 * 完成顺序等。所有判据都是可复算的真实观测。
 */
export function buildReport(lab, options = {}) {
  const expectedIndex = options.expectedIndex ?? lab.count - 1;
  const scenario = options.scenario || 'custom';
  const expectedFrame = lab.frames[expectedIndex];
  const samples = sampleCanvasHexes(lab.canvas);
  const sampleHexes = samples.map((s) => s.hex);
  const allSamplesMatch = sampleHexes.every((hex) =>
    colorsClose(hex, expectedFrame.color, 4)
  );

  const state = lab.reader.getState();
  const completionOrder =
    options.completionOrder || lab.decoder.completionOrder.slice();

  const memoryHeld = lab.registry.liveCount;
  const memoryPeak = lab.registry.peakLive;
  const memoryOk = memoryPeak <= 2 && memoryHeld <= 2;
  const navigationWins =
    state.currentIndex === expectedIndex && allSamplesMatch;

  const report = {
    scenario,
    count: lab.count,
    expectedIndex,
    expectedColor: expectedFrame.color,
    paintedSamples: sampleHexes,
    samplePoints: samples,
    allSamplesMatch,
    currentIndex: state.currentIndex,
    targetIndex: state.targetIndex,
    paintedColor: sampleHexes[0] || null,
    navigationWins,
    memoryOk,
    pass: navigationWins && memoryOk,
    memory: {
      liveHeld: memoryHeld,
      peakHeld: memoryPeak,
      created: lab.registry.createdCount,
      closed: lab.registry.closedCount,
      staleClosed: lab.registry.staleClosedCount,
      evictedClosed: lab.registry.evictedClosedCount,
      disposedClosed: lab.registry.disposedClosedCount,
      heldEntries: lab.registry.heldEntries(),
      limit: 2,
    },
    stats: state.stats,
    completionOrder,
    completionReversed: arraysEqual(completionOrder, reverseRange(lab.count)),
  };
  return report;
}

/** 场景 A：32 帧连续跨过；解码器按确定性延迟自然乱序迟到。 */
export async function runScenario32(lab) {
  if (lab.count !== 32) {
    throw new Error('runScenario32 要求实验台为 32 帧');
  }
  const promises = burstNavigate(lab.reader, 32);
  await lab.reader.whenIdle({ timeoutMs: 30000 });
  await Promise.allSettled(promises);
  return buildReport(lab, {
    expectedIndex: 31,
    scenario: SCENARIO_32,
  });
}

/** 场景 B：45 帧突发定位后，按颠倒顺序（44→0）逐个真实解码完成。 */
export async function runScenario45Reverse(lab) {
  if (lab.count !== 45) {
    throw new Error('runScenario45Reverse 要求实验台为 45 帧');
  }
  const promises = burstNavigate(lab.reader, 45);
  const order = await lab.decoder.drainQueue('reverse');
  await lab.reader.whenIdle({ timeoutMs: 30000 });
  await Promise.allSettled(promises);
  return buildReport(lab, {
    expectedIndex: 44,
    scenario: SCENARIO_45_REVERSE,
    completionOrder: order,
  });
}

/**
 * 朴素基线对照（复现题面缺陷，不参与正确实现的通过判据）：
 *  - fifo + 32：最后完成的恰是最后定位帧 -> 颜色正确，但 32 张全滞留；
 *  - reverse + 45：逆序完成 -> 最终画面被帧 0 覆盖，且 45 张全滞留。
 */
export async function runNaiveComparison(canvas, count, mode) {
  const lab = await createLab({
    canvas,
    count,
    width: canvas.width,
    height: canvas.height,
    policy: { kind: 'manual-queue' },
    readerClass: NaiveFrameReader,
    label: `naive-${count}-${mode}`,
  });
  const promises = burstNavigate(lab.reader, count);
  const order = await lab.decoder.drainQueue(mode === 'reverse' ? 'reverse' : 'fifo');
  await Promise.allSettled(promises);
  // 让最后一批 Promise 反应与像素绘制落定。
  await new Promise((resolve) => setTimeout(resolve, 0));
  const report = buildReport(lab, {
    expectedIndex: count - 1,
    scenario: `naive-${mode}-${count}`,
    completionOrder: order,
  });
  return { lab, report };
}
