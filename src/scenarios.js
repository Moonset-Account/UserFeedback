/**
 * 合成测试场景。所有数据在本文件内构造，无外部输入、无网络。
 * 题目规格：八段曲线（linear/hold），允许段间瞬间跳变；
 * 182 帧双声道样本；短段可只占 2 个采样点；44.1k/48k；
 * 长段从 32 延长到 45 仍须达标；单声道每轮最多 24 个音量事件。
 */

'use strict';

export const SAMPLE_RATES = [44100, 48000];
export const MAX_AMPLITUDE_ERROR = 0.0001;
export const MONO_EVENT_BUDGET = 24;
export const SEGMENT_COUNT = 8;

/**
 * 场景 A：题目主诉样本 —— 8 段、合计 182 帧、含 32 点长段与两个 2 点短段，
 * 线性/恒定混合，且跨段首尾存在多处瞬间跳变。
 */
export function scenarioA182() {
  const segments = [
    { frames: 32, type: 'linear', value0: 0.2, value1: 0.8 }, // 32 点长段
    { frames: 2, type: 'hold', value0: 0.5 }, // 2 点短段 + 跳变 0.8 -> 0.5
    { frames: 40, type: 'linear', value0: 0.5, value1: 0.1 },
    { frames: 2, type: 'linear', value0: 0.9, value1: 0.3 }, // 2 点短斜坡 + 跳变 0.1 -> 0.9
    { frames: 28, type: 'hold', value0: 0.65 }, // 跳变 0.3 -> 0.65
    { frames: 44, type: 'linear', value0: 0.65, value1: 0.65 }, // 等斜率为 0，等价恒定
    { frames: 16, type: 'hold', value0: 0.12 }, // 跳变 0.65 -> 0.12
    { frames: 18, type: 'linear', value0: 0.12, value1: 1.0 },
  ];
  const frames = segments.reduce((n, s) => n + s.frames, 0); // 182
  return { name: 'A-182帧-32点长段-含2点短段', segments, frames };
}

/**
 * 场景 B：把长段从 32 延长到 45（其余结构不变），合计 195 帧。
 */
export function scenarioB195() {
  const segments = [
    { frames: 45, type: 'linear', value0: 0.2, value1: 0.8 }, // 延长后的长段
    { frames: 2, type: 'hold', value0: 0.5 },
    { frames: 40, type: 'linear', value0: 0.5, value1: 0.1 },
    { frames: 2, type: 'linear', value0: 0.9, value1: 0.3 },
    { frames: 28, type: 'hold', value0: 0.65 },
    { frames: 44, type: 'linear', value0: 0.65, value1: 0.65 },
    { frames: 16, type: 'hold', value0: 0.12 },
    { frames: 18, type: 'linear', value0: 0.12, value1: 1.0 },
  ];
  const frames = segments.reduce((n, s) => n + s.frames, 0); // 195
  return { name: 'B-195帧-长段延长到45点', segments, frames };
}

/**
 * 场景 C：全恒定段，每段首尾都是跳变（含 3 个 2 点短段），182 帧。
 */
export function scenarioCHolds() {
  const levels = [0.9, 0.1, 0.75, 0.25, 0.6, 0.4, 0.95, 0.05];
  const lengths = [40, 2, 36, 2, 30, 2, 50, 20]; // 合计 182
  const segments = levels.map((v, i) => ({
    frames: lengths[i],
    type: 'hold',
    value0: v,
    value1: v,
  }));
  const frames = lengths.reduce((a, b) => a + b, 0);
  return { name: 'C-全恒定-处处跳变-含3个2点短段', segments, frames };
}

/**
 * 场景 D：全线性段，首尾相接处刻意连续（无跳变），182 帧。
 */
export function scenarioDAllLinear() {
  const anchors = [0.0, 0.5, 1.0, 0.8, 0.3, 0.0, 0.6, 1.0, 0.2];
  const lengths = [20, 24, 2, 30, 40, 2, 44, 20]; // 合计 182，含两个 2 点斜坡
  const segments = lengths.map((frames, i) => ({
    frames,
    type: 'linear',
    value0: anchors[i],
    value1: anchors[i + 1],
  }));
  const frames = lengths.reduce((a, b) => a + b, 0);
  return { name: 'D-全线性-段间连续-含2点斜坡', segments, frames };
}

/**
 * 场景 E：边界极端——首段即 2 点斜坡（含 t=0 锚点）、末段 2 点、负增益。
 */
export function scenarioEEdge() {
  const segments = [
    { frames: 2, type: 'linear', value0: -1.0, value1: -0.5 },
    { frames: 30, type: 'hold', value0: -0.5 },
    { frames: 45, type: 'linear', value0: -0.5, value1: 0.5 }, // 45 点长段
    { frames: 2, type: 'hold', value0: 0.5 },
    { frames: 26, type: 'linear', value0: 0.5, value1: 0.5 },
    { frames: 18, type: 'hold', value0: 0.0 },
    { frames: 40, type: 'linear', value0: 0.0, value1: -0.25 },
    { frames: 19, type: 'linear', value0: -0.25, value1: -1.0 }, // 末段尾帧 182
  ];
  const frames = segments.reduce((n, s) => n + s.frames, 0); // 182
  return { name: 'E-边界-负增益-首末短段-45点长段', segments, frames };
}

export const ALL_SCENARIOS = [
  scenarioA182,
  scenarioB195,
  scenarioCHolds,
  scenarioDAllLinear,
  scenarioEEdge,
];
