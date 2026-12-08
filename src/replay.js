// 回放与活动解码审计引擎。
//
// 两种口径并存，且都由真实帧的颜色解码驱动：
//   1) correct / step-scoped（题面要求的正确口径）：
//      每一步只在“该步过渡”的采样帧内统计。对该步涉及的至多三张纹理，
//      分别取它们在本步各帧中的最大颜色命中像素数再求和，得到该步的
//      峰值活动解码面积。每步结束即作用域重置 —— 已退出窗口的纹理
//      只可能在它退出的那一步（起点帧）被计入，之后不再残留。
//      因此任意一步的面积上限 = 3 × 128² = 49152 px²（三张）。
//   2) legacy / cumulative（题面缺陷的复现对照）：
//      维护跨所有步骤、所有帧的每纹理峰值保持累计图且从不清理，
//      32 步遍历全部八张纹理后面积达到 8 × 128² = 131072 px²（八张），
//      即题面报告的错误现象。它只作为对照与回归测试的“有牙”基线。

import {
  TEXTURE_COUNT,
  TEXTURE_AREA,
  SAMPLES_PER_STEP,
  PEAK_LIMIT_AREA,
  AREA_EPSILON_PX,
  FOREIGN_PIXEL_BUDGET_PER_STEP,
} from './config.js';
import { SIGNATURES, buildColorLut } from './palette.js';
import { decodeImageData } from './decoder.js';
import {
  mod,
  stepNeighborhood,
  frameVisibleIds,
  nextPos,
} from './geometry.js';

export function createDecoder(lut = buildColorLut(SIGNATURES)) {
  return (imageData) => decodeImageData(imageData, lut, TEXTURE_COUNT);
}

function nowMs() {
  return typeof performance !== 'undefined' && performance.now ? performance.now() : Date.now();
}

// 审计单步：frameRenderer(from, dir, p) 必须返回真实/软件渲染的一帧 RGBA。
export function auditStep(frameRenderer, from, dir, options = {}) {
  const samples = options.samples ?? SAMPLES_PER_STEP;
  const decode = options.decode ?? createDecoder();
  const neighborhood = stepNeighborhood(from, dir);
  const involvedIds = neighborhood.map((s) => s.textureId);
  const perTextureMax = new Array(TEXTURE_COUNT).fill(0);
  const frames = [];
  let peakFrameArea = 0;
  let peakFrameCounts = null;
  let leakCount = 0;
  const leakDetails = [];

  for (let k = 0; k < samples; k += 1) {
    const p = samples === 1 ? 0 : k / (samples - 1);
    const image = frameRenderer(from, dir, p);
    const dec = decode(image);
    const visible = frameVisibleIds(from, dir, p);
    const visibleSet = new Set(visible);

    for (let id = 0; id < TEXTURE_COUNT; id += 1) {
      if (dec.counts[id] > perTextureMax[id]) perTextureMax[id] = dec.counts[id];
      // 实际颜色里出现了该帧几何上根本不可见的纹理证据 => 泄漏/残留。
      if (dec.counts[id] > 0 && !visibleSet.has(id)) {
        leakCount += dec.counts[id];
        leakDetails.push({ p, textureId: id, pixels: dec.counts[id] });
      }
    }
    if (dec.area > peakFrameArea) {
      peakFrameArea = dec.area;
      peakFrameCounts = dec.counts.slice();
    }
    frames.push({
      p: Number(p.toFixed(4)),
      area: dec.area,
      other: dec.other,
      counts: dec.counts.slice(),
      visibleIds: visible,
    });
  }

  const stepArea = perTextureMax.reduce((sum, c) => sum + c, 0);
  return {
    from: mod(from, TEXTURE_COUNT),
    dir,
    endPos: nextPos(from, dir),
    involvedIds,
    roles: neighborhood.map((s) => ({ textureId: s.textureId, role: s.role })),
    frames,
    perTextureMax,
    stepArea,
    stepTextures: stepArea / TEXTURE_AREA,
    peakFrameArea,
    peakFrameTextures: peakFrameArea / TEXTURE_AREA,
    peakFrameCounts,
    leakCount,
    leakDetails,
  };
}

// 跑完整回放脚本并汇总正确口径与遗留累计口径。
export function runReplay(actions, frameRenderer, options = {}) {
  const startPos = options.startPos ?? 0;
  const samples = options.samples ?? SAMPLES_PER_STEP;
  const decode = options.decode ?? createDecoder();
  let pos = startPos;
  const steps = [];
  const legacyPeakHold = new Array(TEXTURE_COUNT).fill(0); // 跨步不清的累计图

  const t0 = nowMs();
  for (let index = 0; index < actions.length; index += 1) {
    const dir = actions[index] >= 0 ? 1 : -1;
    const step = auditStep(frameRenderer, pos, dir, { samples, decode });
    step.index = index;
    step.action = dir;
    steps.push(step);
    for (let id = 0; id < TEXTURE_COUNT; id += 1) {
      if (step.perTextureMax[id] > legacyPeakHold[id]) legacyPeakHold[id] = step.perTextureMax[id];
    }
    pos = step.endPos;
  }
  const durationMs = nowMs() - t0;

  const peakStepArea = steps.reduce((m, s) => Math.max(m, s.stepArea), 0);
  const peakFrameArea = steps.reduce((m, s) => Math.max(m, s.peakFrameArea), 0);
  const leakTotal = steps.reduce((n, s) => n + s.leakCount, 0);
  const legacyCumulativeArea = legacyPeakHold.reduce((sum, c) => sum + c, 0);
  const coveredTextures = legacyPeakHold.reduce((n, c) => (c > TEXTURE_AREA * 0.5 ? n + 1 : n), 0);

  // 题面硬条件：任意一步的峰值活动解码面积 <= 三张（含颜色分类容差）。
  const invariantHold = peakStepArea <= PEAK_LIMIT_AREA + AREA_EPSILON_PX;
  // 几何外颜色证据预算：容差仅用于量化/混合边缘噪声；真实残留泄漏会远超预算。
  const leakBudget = actions.length * FOREIGN_PIXEL_BUDGET_PER_STEP;
  const noLeaks = leakTotal <= leakBudget;

  return {
    kind: 'replay',
    actionCount: actions.length,
    startPos,
    endPos: mod(pos, TEXTURE_COUNT),
    samplesPerStep: samples,
    steps,
    peakStepArea,
    peakStepTextures: peakStepArea / TEXTURE_AREA,
    peakFrameArea,
    peakFrameTextures: peakFrameArea / TEXTURE_AREA,
    limitArea: PEAK_LIMIT_AREA,
    limitTextures: 3,
    leakTotal,
    leakBudget,
    noLeaks,
    invariantHold,
    pass: invariantHold && noLeaks,
    // 缺陷对照口径
    legacyPeakHold,
    legacyCumulativeArea,
    legacyCumulativeTextures: legacyCumulativeArea / TEXTURE_AREA,
    coveredTextures,
    // 题面“峰值活动解码面积达到八张”的可核判定：八个槽位都有近完整的
    // 颜色证据峰值（每槽 > 半张），且累计面积 ≥ 7.5 张（给分类边缘噪声留余量；
    // 合成调色板下实测通常接近 8.000）。
    defectReachedEight: coveredTextures === TEXTURE_COUNT
      && legacyCumulativeTextures >= TEXTURE_COUNT * 0.94,
    durationMs: Number(durationMs.toFixed(2)),
  };
}
