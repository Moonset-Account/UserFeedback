// 调用方提供的时区变更表。
//
// 表项（transition）描述一次 UTC 转换点上的偏移切换：
//   {
//     at:               number | Date | ISOString,  // UTC 转换点（绝对时刻）
//     beforeOffsetMin: number,                     // 转换点之前生效的偏移（当地-UTC，分钟）
//     afterOffsetMin:  number,                     // 转换点当时及之后生效的偏移
//   }
// 表无需预先排序，构造时按 at 排序。
//
// 关键几何（设一次切换偏移由 b 变为 a，单位分钟，K=60000ms）：
//   转换点 t 处，切换前墙钟为 Wb = t + b*K，切换后墙钟为 Wa = t + a*K。
//   - 秋季回拨 a < b（时钟倒退 Δ=b-a 分钟）：墙钟区间 [Wa, Wb) 出现两次。
//       第一次（旧偏移 b）对应 UTC [t-Δ*K, t)，序号 1；
//       第二次（新偏移 a）对应 UTC [t, t+Δ*K)，序号 2。
//   - 春季前跳 a > b（时钟前进 Δ=a-b 分钟）：墙钟区间 [Wb, Wa) 根本不存在，
//       即被跳过的 Δ 分钟，不产生任何可用 UTC 段。
//
// 映射算法：把 UTC 轴按转换点切成恒定偏移的 piece；对每个 piece，把目标本地
// 墙钟区间在该偏移下仿射映射到 UTC，再与 piece 的 UTC 范围求交。每个非空交
// 集就是一段“该墙钟时间在该偏移制度下真实存在”的 UTC 区间。秋季重复小时因
// 相邻两个 piece 各交出一段而天然得到两次表示；随后按签发时选择剪掉未授权的
// 那一次；春季跳空则两侧交集都为空，自然消失。

import { MINUTE_MS, formatWall, toEpochMs } from './date-utils.mjs';
import { subtractPieces } from './interval.mjs';

const FALL_CHOICES = new Set(['first', 'second', 'both']);

export function createTimezone(spec = {}) {
  if (!spec || typeof spec !== 'object') {
    throw new Error('createTimezone(spec): 需要 { transitions, initialOffsetMin? }');
  }

  const rawTransitions = Array.isArray(spec.transitions) ? spec.transitions : [];
  const transitions = rawTransitions.map((t, i) => {
    if (!t || typeof t !== 'object') {
      throw new Error(`transitions[${i}] 必须是 { at, beforeOffsetMin, afterOffsetMin }`);
    }
    const at = toEpochMs(t.at, `transitions[${i}].at`);
    const beforeOffsetMin = Number(t.beforeOffsetMin);
    const afterOffsetMin = Number(t.afterOffsetMin);
    if (!Number.isFinite(beforeOffsetMin)) {
      throw new Error(`transitions[${i}].beforeOffsetMin 必须是数字（分钟）`);
    }
    if (!Number.isFinite(afterOffsetMin)) {
      throw new Error(`transitions[${i}].afterOffsetMin 必须是数字（分钟）`);
    }
    return { at, beforeOffsetMin, afterOffsetMin };
  }).sort((a, b) => a.at - b.at);

  const initialOffsetMin =
    spec.initialOffsetMin !== undefined && spec.initialOffsetMin !== null
      ? Number(spec.initialOffsetMin)
      : (transitions[0]?.beforeOffsetMin ?? 0);
  if (!Number.isFinite(initialOffsetMin)) {
    throw new Error('initialOffsetMin 必须是数字（分钟）');
  }

  /** UTC 绝对时刻 -> 当时生效的偏移（分钟）。转换点 at 本身采用 after 偏移。 */
  function offsetAt(value) {
    const u = toEpochMs(value, 'at');
    let offset = initialOffsetMin;
    for (const t of transitions) {
      if (t.at <= u) offset = t.afterOffsetMin;
      else break;
    }
    return offset;
  }

  /** UTC 轴上的恒定偏移分段：[{ start, end, offsetMin }]，端点可为 ±Infinity。 */
  function offsetPieces() {
    const pieces = [];
    let start = -Infinity;
    let offset = initialOffsetMin;
    for (const t of transitions) {
      pieces.push({ start, end: t.at, offsetMin: offset });
      start = t.at;
      offset = t.afterOffsetMin;
    }
    pieces.push({ start, end: Infinity, offsetMin: offset });
    return pieces;
  }

  /**
   * 本地墙钟半开区间 [wallStartMs, wallEndMs) -> 真实 UTC 段数组。
   * @param {number} wallStartMs 朴素 wallMs（见 date-utils 说明）
   * @param {number} wallEndMs
   * @param {{fallOccurrence?: 'first'|'second'|'both'}} [options]
   * @returns {Array<{start:number,end:number,offsetMin:number}>}
   */
  function mapWallInterval(wallStartMs, wallEndMs, options = {}) {
    const choice = options.fallOccurrence ?? 'both';
    if (!FALL_CHOICES.has(choice)) {
      throw new Error(`fallOccurrence 只能是 'first' | 'second' | 'both'，收到 ${JSON.stringify(choice)}`);
    }
    if (!Number.isFinite(wallStartMs) || !Number.isFinite(wallEndMs)) {
      throw new Error('mapWallInterval 需要有限的 wallStartMs/wallEndMs');
    }
    if (wallStartMs > wallEndMs) {
      throw new Error('mapWallInterval: wallStartMs 不能晚于 wallEndMs（跨午夜请在展开层把结束平移到次日轴）');
    }
    if (wallStartMs === wallEndMs) return [];

    const pieces = offsetPieces();
    let segments = [];
    for (const p of pieces) {
      // 墙钟区间在该偏移下的仿射 UTC 像
      const mappedStart = wallStartMs - p.offsetMin * MINUTE_MS;
      const mappedEnd = wallEndMs - p.offsetMin * MINUTE_MS;
      // 与该偏移制度在 UTC 轴上的有效范围求交
      const start = Math.max(mappedStart, p.start);
      const end = Math.min(mappedEnd, p.end);
      if (start < end) {
        segments.push({ start, end, offsetMin: p.offsetMin });
      }
    }

    // 按签发选择剪掉秋季重复小时中未被授权的那一次。
    const cuts = [];
    for (const t of transitions) {
      if (t.afterOffsetMin >= t.beforeOffsetMin) continue; // 仅回拨产生重复
      const deltaMin = t.beforeOffsetMin - t.afterOffsetMin; // 回退分钟数（通常 60）
      const firstOccurrence = { start: t.at - deltaMin * MINUTE_MS, end: t.at };
      const secondOccurrence = { start: t.at, end: t.at + deltaMin * MINUTE_MS };
      if (choice === 'first') cuts.push(secondOccurrence);
      else if (choice === 'second') cuts.push(firstOccurrence);
    }
    if (cuts.length > 0) {
      segments = subtractPieces(segments, cuts);
    }

    return segments.sort((a, b) => (a.start - b.start) || (a.end - b.end));
  }

  /**
   * 描述一个绝对时刻对应的本地墙钟，以及它是否落在秋季重复小时内、
   * 是第几次出现（序号 1=回拨前的早一次，2=回拨后的晚一次）。
   */
  function describeAt(value) {
    const utcMs = toEpochMs(value, 'at');
    const offsetMin = offsetAt(utcMs);
    const wallMs = utcMs + offsetMin * MINUTE_MS;
    const local = formatWall(wallMs);

    let repeatedHour = false;
    let occurrence = null;
    let fold = null;

    for (const t of transitions) {
      if (t.afterOffsetMin >= t.beforeOffsetMin) continue;
      const deltaMin = t.beforeOffsetMin - t.afterOffsetMin;
      const overlapStartWall = t.at + t.afterOffsetMin * MINUTE_MS; // Wa（第二次的墙钟起点）
      const overlapEndWall = t.at + t.beforeOffsetMin * MINUTE_MS; // Wb（第一次的墙钟终点）
      if (!(overlapStartWall <= wallMs && wallMs < overlapEndWall)) continue;

      repeatedHour = true;
      const firstStart = t.at - deltaMin * MINUTE_MS;
      const secondStart = t.at;
      const firstEnd = t.at;
      const secondEnd = t.at + deltaMin * MINUTE_MS;
      if (firstStart <= utcMs && utcMs < firstEnd) {
        occurrence = 1;
      } else if (secondStart <= utcMs && utcMs < secondEnd) {
        occurrence = 2;
      } else {
        occurrence = offsetMin === t.beforeOffsetMin ? 1 : 2;
      }
      fold = {
        transitionAt: t.at,
        repeatedHourLocal: formatWall(overlapStartWall).time,
        repeatedHourEndLocal: formatWall(overlapEndWall).time,
        ordinal: occurrence,
      };
      break;
    }

    return { utcMs, offsetMin, wallMs, local, repeatedHour, occurrence, fold };
  }

  return {
    kind: 'timezone-table',
    transitions,
    initialOffsetMin,
    offsetAt,
    offsetPieces: offsetPieces,
    mapWallInterval,
    describeAt,
  };
}

/** 判断传入对象是否已是 createTimezone 的产物。 */
export function isTimezone(value) {
  return Boolean(value && typeof value === 'object' && typeof value.offsetAt === 'function' &&
    typeof value.mapWallInterval === 'function' && typeof value.describeAt === 'function');
}
