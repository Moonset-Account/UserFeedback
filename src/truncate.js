// 窄栏标本名截断。
//
// 不变量：
//   1. 输出始终以固定尾标 suffix（题目里是 "…/07"）结尾；
//   2. 前缀只能在完整字素簇边界上截断；
//   3. 前缀宽度 <= 可用宽度（栏宽 - 尾标宽）；
//   4. 前缀宽度随字素个数单调不减（任何字形的排版前进量 >= 0），
//      因此“最长可容纳前缀”是一个有序判定，可以二分。
//
// measureWidth: (text: string) => number，必须模拟真实渲染；
// 同一字体/字号下前缀串越长不会越窄，这里不做缓存——计数即真实探测次数。

import { segmentGraphemes } from './grapheme.js';

/**
 * 二分查找的理论探测上界（不含尾标那次测量）。
 * n=37 -> 6，n=24 -> 5；加上尾标 1 次正好是题面的 7 / 6。
 * 等价于 ceil(log2(n + 1))，用纯整数实现，避免浮点边界问题。
 */
export function binaryBudget(n) {
  let probes = 0;
  let size = n + 1;
  while (size > 1) {
    size = (size + 1) >> 1;
    probes += 1;
  }
  return probes;
}

function makeState(measureWidth) {
  return {
    measureWidth,
    prefixMeasurements: 0,
    suffixMeasurements: 0,
    measurements: 0,
  };
}

function measure(state, text, kind) {
  state.measurements += 1;
  if (kind === 'suffix') state.suffixMeasurements += 1;
  else state.prefixMeasurements += 1;
  return state.measureWidth(text);
}

function runSearch(segments, avail, state, mode) {
  const n = segments.length;
  if (n === 0) return { count: 0, width: 0 };

  if (mode === 'exhaustive') {
    // 参照实现：从第 1 个字素起逐个试，直到放不下（题目故事里的做法）。
    let width = 0;
    let count = 0;
    for (let k = 1; k <= n; k += 1) {
      const w = measure(state, segments.slice(0, k).join(''), 'prefix');
      if (w > avail) break;
      width = w;
      count = k;
    }
    return { count, width };
  }

  // 二分：在 [0, n] 上找最大可行 k。
  // k=0（空前缀）宽度恒为 0，天然可行，因此 lo 不需要测量；
  // 每个循环探测一个新的完整字素前缀，探测次数上界 = ceil(log2(n+1))。
  let lo = 0;
  let hi = n;
  let loWidth = 0;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1; // 上中位，避免两元素时死循环
    const w = measure(state, segments.slice(0, mid).join(''), 'prefix');
    if (w <= avail) {
      lo = mid;
      loWidth = w;
    } else {
      hi = mid - 1;
    }
  }
  return { count: lo, width: loWidth };
}

/**
 * 截断主入口。
 * @param {object} opts
 * @param {string} opts.text        原始标本名
 * @param {number} opts.columnWidth 栏宽（px）
 * @param {string} opts.suffix      固定尾标，默认 "…/07"
 * @param {Function} opts.measureWidth 文本测宽函数
 * @param {'binary'|'exhaustive'} [opts.mode='binary']
 */
export function truncateLabel(opts) {
  const {
    text,
    columnWidth,
    suffix = '…/07',
    measureWidth,
    mode = 'binary',
  } = opts;

  if (typeof measureWidth !== 'function') {
    throw new TypeError('measureWidth must be a function');
  }
  if (!(columnWidth >= 0) || Number.isNaN(columnWidth)) {
    throw new RangeError('columnWidth must be a non-negative number');
  }

  const state = makeState(measureWidth);
  const segments = segmentGraphemes(text ?? '');

  // 尾标必须露出；它本身先测一次（题面计数把这 1 次算在内）。
  const suffixWidth = measure(state, suffix, 'suffix');
  const avail = columnWidth - suffixWidth;

  let count;
  let prefixWidth;
  if (avail <= 0) {
    // 栏宽连尾标都放不下：前缀只能为空，仍保证输出尾标本身。
    count = 0;
    prefixWidth = 0;
  } else {
    ({ count, width: prefixWidth } = runSearch(segments, avail, state, mode));
  }

  const prefix = segments.slice(0, count).join('');
  const visible = prefix + suffix;
  const overflow = suffixWidth > columnWidth;

  return {
    visible,
    prefix,
    suffix,
    graphemeCount: count,
    totalGraphemes: segments.length,
    segments,
    prefixWidth,
    suffixWidth,
    availableForPrefix: avail,
    overflow,
    measurements: state.measurements,
    prefixMeasurements: state.prefixMeasurements,
    suffixMeasurements: state.suffixMeasurements,
    budget: binaryBudget(segments.length) + 1, // 含尾标
    prefixBudget: binaryBudget(segments.length),
    mode,
  };
}
