/**
 * 双轨剪辑页 —— 纯领域模型（无 DOM、无定时器，可直接在 Node 与浏览器中测试）。
 *
 * 核心约定：区间为半开区间 [start, end)。
 * 题面边界要求：“同刻结束和开始只算当刻仍有效的区间”。
 *  - t === end   → 该区间在当刻已失效（结束时刻不算）；
 *  - t === start → 该区间在当刻已有效（开始时刻算）。
 */

/** 判定区间在时刻 t 是否仍有效（半开语义）。 */
export function isActiveAt(interval, t) {
  if (!interval || typeof t !== 'number' || !Number.isFinite(t)) return false;
  return interval.start <= t && t < interval.end;
}

/** 返回时刻 t 仍有效的全部区间（保持输入顺序）。 */
export function activeIntervals(intervals, t) {
  return (intervals ?? []).filter((iv) => isActiveAt(iv, t));
}

/** 时刻 t 的区间覆盖数（当刻仍有效的区间个数）。 */
export function coverageAt(intervals, t) {
  return activeIntervals(intervals, t).length;
}

/**
 * 边界明细：在时刻 t 同时发生“结束”与“开始”的区间。
 * 用于核验 t=4 这类同刻交接点。
 */
export function boundaryAt(intervals, t) {
  const list = intervals ?? [];
  return {
    time: t,
    ending: list.filter((iv) => iv.end === t),
    starting: list.filter((iv) => iv.start === t),
    active: activeIntervals(list, t),
  };
}

/** 把秒数限制在 [0, duration]，并修正浮点噪声（如 0.1+0.2）。 */
export function clampTime(t, duration) {
  if (!Number.isFinite(t)) return 0;
  const eps = 1e-9;
  let v = t;
  if (v < 0 && v > -eps) v = 0;
  if (v > duration && v < duration + eps) v = duration;
  return Math.min(duration, Math.max(0, v));
}

/** 秒 → 时间轴像素 x（与 CSS 中 --pps 保持同一换算）。 */
export function timeToX(t, pixelsPerSecond) {
  return clampTime(t, Number.POSITIVE_INFINITY) * pixelsPerSecond;
}

/** 时间轴像素 x → 秒（点击/拖拽反算）。 */
export function xToTime(x, pixelsPerSecond, duration) {
  return clampTime(x / pixelsPerSecond, duration);
}

/**
 * 几何稳定性判定：波形到达前后某条播放头/轨道锚点的视口纵坐标差。
 * 题面验收阈值：≤ 1 像素。
 */
export function isYStable(beforeY, afterY, tolerancePx = 1) {
  return Number.isFinite(beforeY) && Number.isFinite(afterY)
    && Math.abs(afterY - beforeY) <= tolerancePx;
}

/** 格式化时刻读数，统一保留两位小数（4 → "4.00"）。 */
export function formatTime(t) {
  return (Math.round((t + Number.EPSILON) * 100) / 100).toFixed(2);
}
