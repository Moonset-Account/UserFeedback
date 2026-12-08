/**
 * 合成输入与验收场景定义（仅使用本地生成的确定性数据，无任何外部输入）。
 * 浏览器验收页与 Node 核心测试共用本文件，保证两边核对的是同一组输入与预期位置。
 */
import { VIEW_WIDTH, mulberry32 } from './waveform.js';

/**
 * 生成一段确定性的合成波形缓冲：
 *  - 缓慢正弦基线 + 固定种子的小幅噪声；
 *  - 周期性正向脉冲串（每 trainEveryColumns 列一个三角脉冲）；
 *  - 一个唯一的全局最高峰（peakIndex，顶点振幅 peakAmplitude）；
 *  - 一个极窄的反向脉冲（默认仅 1 个采样点，振幅 reverseAmplitude，为全局最低）。
 *
 * 所有位置均以“绝对样本下标”给出，滚动窗口由 model.windowStart 决定。
 *
 * @param {object} o
 * @returns {{samples: Float64Array, meta: object}}
 */
export function makeSyntheticBuffer(o = {}) {
  const {
    samplesPerColumn = 32,
    totalColumns = 128,
    seed = 49527, // 与任务 UID 无关的固定合成种子，仅保证可复现
    peakColumn = 10,
    peakOffset = 16,
    peakAmplitude = 1.0,
    reverseColumn = 37,
    reverseOffset = 5,
    reverseAmplitude = -0.95,
    reverseWidth = 1,
    trainEveryColumns = 6,
    trainAmplitude = 0.72,
    noiseAmplitude = 0.012,
  } = o;

  const ppc = samplesPerColumn;
  const n = totalColumns * ppc;
  const samples = new Float64Array(n);
  const rand = mulberry32(seed);

  for (let i = 0; i < n; i += 1) {
    // 每列覆盖的正弦相位跨度恒定为 0.4π（周期 = ppc*5 个样本），便于 32/45 对照
    let v = 0.1 * Math.sin((2 * Math.PI * i) / (ppc * 5));
    v += (rand() * 2 - 1) * noiseAmplitude;
    samples[i] = v;
  }

  // 正向脉冲串：列内中部的窄三角脉冲（最大 0.72 + 基线/噪声 < 0.85，低于指定峰）
  for (let c = 0; c < totalColumns; c += 1) {
    if (c % trainEveryColumns !== 2) continue;
    const center = c * ppc + Math.floor(ppc / 2);
    for (let d = -2; d <= 2; d += 1) {
      const i = center + d;
      if (i >= 0 && i < n) samples[i] += trainAmplitude * (1 - Math.abs(d) / 3);
    }
  }

  // 指定全局最高峰：±1 样本的小三角 + 精确顶点覆盖，保证唯一 max
  const peakIndex = peakColumn * ppc + peakOffset;
  for (let d = -1; d <= 1; d += 1) {
    const i = peakIndex + d;
    if (i >= 0 && i < n) samples[i] += peakAmplitude * (d === 0 ? 1 : 0.5);
  }
  samples[peakIndex] = peakAmplitude;

  // 指定极窄反向脉冲：reverseWidth 个采样，第一个最深（默认宽度 1 = 每列 32/45 点中的单点）
  const reverseIndex = reverseColumn * ppc + reverseOffset;
  for (let k = 0; k < reverseWidth; k += 1) {
    const i = reverseIndex + k;
    if (i >= 0 && i < n) samples[i] = reverseAmplitude + (k === 0 ? 0 : 0.02 * k);
  }

  return {
    samples,
    meta: {
      seed,
      ppc,
      totalColumns,
      n,
      peakIndex,
      peakColumn,
      peakOffset,
      peakAmplitude,
      reverseIndex,
      reverseColumn,
      reverseOffset,
      reverseAmplitude,
      reverseWidth,
    },
  };
}

/** 题面第一步：32 点/列、无滚动，峰在第 10 列、反向脉冲在第 37 列。 */
export function scenarioStepA() {
  const ppc = 32;
  const buf = makeSyntheticBuffer({
    samplesPerColumn: ppc,
    totalColumns: 128,
    peakColumn: 10,
    peakOffset: 16,
    reverseColumn: 37,
    reverseOffset: 5,
    reverseWidth: 1,
  });
  const windowStart = 0;
  const model = {
    name: 'A: 32 点/列，初始窗口',
    samples: buf.samples,
    samplesPerColumn: ppc,
    windowStart,
    columns: VIEW_WIDTH,
    domain: [-1, 1],
    baseline: 0,
  };
  const expected = {
    ppc,
    windowSamples: VIEW_WIDTH * ppc, // 3072
    baselineDrawCalls: VIEW_WIDTH * ppc, // 旧实现 = 3072
    peakViewColumn: Math.floor((buf.meta.peakIndex - windowStart) / ppc), // 10
    reverseViewColumn: Math.floor((buf.meta.reverseIndex - windowStart) / ppc), // 37
    maxFixedDrawCalls: VIEW_WIDTH * 2, // 192
  };
  return { id: 'A-32', model, meta: buf.meta, expected };
}

/**
 * 题面第二步：每列增加到 45 点，移动脉冲（峰移到第 25 列列首 offset=0，
 * 反向脉冲移到第 60 列列末 offset=44），并滚动 20 列（windowStart=20*45）。
 * 滚动后视口中：峰在第 5 列、反向脉冲在第 40 列。
 */
export function scenarioStepB() {
  const ppc = 45;
  const scrollColumns = 20;
  const windowStart = scrollColumns * ppc;
  const peakAbsColumn = 25;
  const peakOffset = 0; // 恰为列首采样（边界归属）
  const reverseAbsColumn = 60;
  const reverseOffset = 44; // 45 点/列的最后一个采样（列末边界）
  const buf = makeSyntheticBuffer({
    samplesPerColumn: ppc,
    totalColumns: 128,
    peakColumn: peakAbsColumn,
    peakOffset,
    reverseColumn: reverseAbsColumn,
    reverseOffset,
    reverseWidth: 1,
  });
  const model = {
    name: 'B: 45 点/列，脉冲已移动并滚动 20 列',
    samples: buf.samples,
    samplesPerColumn: ppc,
    windowStart,
    columns: VIEW_WIDTH,
    domain: [-1, 1],
    baseline: 0,
  };
  const expected = {
    ppc,
    scrollColumns,
    windowSamples: VIEW_WIDTH * ppc, // 4320
    baselineDrawCalls: VIEW_WIDTH * ppc, // 旧实现 = 4320
    peakViewColumn: Math.floor((buf.meta.peakIndex - windowStart) / ppc), // 5
    reverseViewColumn: Math.floor((buf.meta.reverseIndex - windowStart) / ppc), // 40
    maxFixedDrawCalls: VIEW_WIDTH * 2,
  };
  return { id: 'B-45-moved-scroll', model, meta: buf.meta, expected };
}

/** B 之后再滚动 7 列，核对极窄反向脉冲仍在新列可见。 */
export function scenarioStepBScrollFurther(stepB, extraScrollColumns = 7) {
  const ppc = stepB.model.samplesPerColumn;
  const model = {
    ...stepB.model,
    name: `B2: 在 B 基础上再滚动 ${extraScrollColumns} 列`,
    windowStart: stepB.model.windowStart + extraScrollColumns * ppc,
  };
  const expectedReverseViewColumn = Math.floor(
    (stepB.meta.reverseIndex - model.windowStart) / ppc,
  );
  return { id: 'B2-scroll-again', model, meta: stepB.meta, expected: { reverseViewColumn: expectedReverseViewColumn, extraScrollColumns } };
}

/* ------------------------------- 边界条件模型 ------------------------------- */

/** 全平信号（所有采样为 0）。 */
export function flatModel(ppc = 32, value = 0) {
  const samples = new Float64Array(VIEW_WIDTH * ppc).fill(value);
  return {
    id: 'E-flat',
    model: { name: '全平信号', samples, samplesPerColumn: ppc, windowStart: 0, domain: [-1, 1], baseline: 0 },
    expected: { columns: VIEW_WIDTH, calls: VIEW_WIDTH }, // 每列 1 次
  };
}

/** 每列极值完全相同、仅每列点数不同的一对模型（验证点数增加不增加绘制调用）。 */
export function sameExtremaPair() {
  const build = (ppc) => {
    const samples = new Float64Array(VIEW_WIDTH * ppc);
    for (let c = 0; c < VIEW_WIDTH; c += 1) {
      const base = c * ppc;
      samples[base] = 0.6; // 列内最大值（列首）
      samples[base + ppc - 1] = -0.8; // 列内最小值（列末）
      for (let k = 1; k < ppc - 1; k += 1) samples[base + k] = 0;
    }
    return { samples, samplesPerColumn: ppc, windowStart: 0, domain: [-1, 1], baseline: 0 };
  };
  return {
    id: 'E-ppc-invariant',
    a: { ppc: 32, model: build(32) },
    b: { ppc: 45, model: build(45) },
    expectedCalls: VIEW_WIDTH * 2, // 每列都跨零 -> 2 次
  };
}

/** 单列中只有 1 个极窄反向采样，其余为小幅正向。 */
export function singleNarrowReverseModel(ppc = 45, column = 50, offset = 20) {
  const samples = new Float64Array(VIEW_WIDTH * ppc).fill(0.2);
  const reverseIndex = column * ppc + offset;
  samples[reverseIndex] = -0.9;
  return {
    id: 'E-single-narrow-reverse',
    model: { name: '单列单点反向脉冲', samples, samplesPerColumn: ppc, windowStart: 0, domain: [-1, 1], baseline: 0 },
    expected: { reverseIndex, column, offset, reverseValue: -0.9, calls: VIEW_WIDTH + 1 }, // 95 列 1 次 + 脉冲列 2 次
  };
}

/** 反向脉冲恰好在某列第一个采样（半开区间边界归属）。 */
export function boundaryAlignedPulseModel(ppc = 32, column = 40) {
  const samples = new Float64Array(VIEW_WIDTH * ppc).fill(0.15);
  const pulseIndex = column * ppc; // 列 c 的 start
  samples[pulseIndex] = -0.99;
  return {
    id: 'E-boundary-aligned',
    model: { name: '脉冲对齐列首边界', samples, samplesPerColumn: ppc, windowStart: 0, domain: [-1, 1], baseline: 0 },
    expected: { pulseIndex, column },
  };
}

/** 同一列同时含量程端点 +1 与 -1：应覆盖到第 0 行与第 H-1 行。 */
export function domainEdgeModel(ppc = 32) {
  const samples = new Float64Array(VIEW_WIDTH * ppc).fill(0);
  samples[0] = 1; // 第 0 列列首
  samples[ppc - 1] = -1; // 第 0 列列末
  return {
    id: 'E-domain-edge',
    model: { name: '量程端点', samples, samplesPerColumn: ppc, windowStart: 0, domain: [-1, 1], baseline: 0 },
    expected: { topRow: 0, bottomRow: 71 },
  };
}

/** 数据短于 96 列：100 个采样、ppc=32 => 3 个满列 + 1 个 4 点列 + 92 个空列。 */
export function shortDataModel() {
  const ppc = 32;
  const samples = new Float64Array(100);
  for (let i = 0; i < 100; i += 1) samples[i] = 0.2 * Math.sin(i / 3);
  return {
    id: 'E-short-data',
    model: { name: '短数据（100 采样）', samples, samplesPerColumn: ppc, windowStart: 0, domain: [-1, 1], baseline: 0 },
    expected: { nonEmptyColumns: 4, emptyColumns: VIEW_WIDTH - 4 },
  };
}

/** 空缓冲。 */
export function emptyModel() {
  return {
    id: 'E-empty',
    model: { name: '空数据', samples: new Float64Array(0), samplesPerColumn: 32, windowStart: 0, domain: [-1, 1], baseline: 0 },
    expected: { calls: 0 },
  };
}

/** 最坏情况：每列都有 +1 与 -1，96 列全部跨零 -> 恰好 192 次绘制。 */
export function worstCaseCrossingModel(ppc = 32) {
  const samples = new Float64Array(VIEW_WIDTH * ppc);
  for (let c = 0; c < VIEW_WIDTH; c += 1) {
    samples[c * ppc] = 1;
    samples[c * ppc + 1] = -1;
  }
  return {
    id: 'E-worst-192',
    model: { name: '每列跨零（最坏绘制数）', samples, samplesPerColumn: ppc, windowStart: 0, domain: [-1, 1], baseline: 0 },
    expected: { calls: VIEW_WIDTH * 2 },
  };
}
