// 帧界轮次的 Performance 时间线记录 / 汇总 / 精确清理。
//
// 命名约定（与题面样例对齐）：
//   - 本轮逐段曝光度量统一使用通道名 `exposure/window`（与其他业务的 `other/window`
//     共享 `/window` 同名后缀，但全名不同）。
//   - 每条原始记录的开/关边界使用可跨轮复用的短标签名 `s0/e0、s1/e1…`；
//     每轮汇总后按确切名称清除，因此下一轮可安全复用同一批短名。
//
// 清理纪律：只调用 clearMarks(确切短名) 与 clearMeasures(确切通道名)，
// 绝不调用无参 clearMarks()/clearMeasures()（那会删掉 other/window 等他业务记录）。

import { mergeIntervals, intervalsFromEvents, roundMs } from '../core/interval.js';
import { FOREIGN_RECORD } from '../core/scenarios.js';

export const OUR_CHANNEL = 'exposure/window';
export const FOREIGN_NAME = FOREIGN_RECORD.name; // 'other/window'

const probeCache = new WeakMap();

/** 探测当前 perf 是否支持 performance.measure(name, {start,end}) 时间戳选项。 */
function supportsMeasureTimestamps(perf) {
  if (!perf || typeof perf.measure !== 'function' || typeof perf.now !== 'function') return false;
  if (probeCache.has(perf)) return probeCache.get(perf);
  let supported = false;
  const probeName = '__exposure_lab_probe__';
  try {
    const t0 = perf.now();
    perf.measure(probeName, { start: t0, end: t0 + 1 });
    const entries = typeof perf.getEntriesByName === 'function' ? perf.getEntriesByName(probeName) : [];
    supported = Array.isArray(entries) && entries.length === 1 && Math.abs(Number(entries[0].duration) - 1) < 1e-6;
    if (typeof perf.clearMeasures === 'function') perf.clearMeasures(probeName);
  } catch {
    supported = false;
  }
  probeCache.set(perf, supported);
  return supported;
}

function countByName(perf, name, type) {
  try {
    if (typeof perf.getEntriesByName !== 'function') return 0;
    const entries = type ? perf.getEntriesByName(name, type) : perf.getEntriesByName(name);
    return Array.isArray(entries) ? entries.length : 0;
  } catch {
    return 0;
  }
}

function addMark(perf, name, timestamp, detail) {
  if (typeof perf.mark !== 'function') return;
  // 优先把合成毫秒映射到 Performance 时间轴上的精确时刻；旧浏览器不支持 options.startTime 时退回普通打点。
  try {
    perf.mark(name, { startTime: timestamp, detail });
  } catch {
    try {
      perf.mark(name);
    } catch {
      /* 时间线不可用时不影响纯函数汇总结果 */
    }
  }
}

function addMeasure(perf, channel, startMark, endMark, startTs, endTs, detail, optionsMode) {
  if (typeof perf.measure !== 'function') return;
  try {
    if (optionsMode) {
      perf.measure(channel, { start: startTs, end: endTs, detail });
      return;
    }
    perf.measure(channel, startMark, endMark);
  } catch {
    try {
      perf.measure(channel, startMark, endMark);
    } catch {
      /* 同上 */
    }
  }
}

/**
 * 确保其他业务的同名后缀记录 `other/window` 存在（幂等）。
 * 这是“别人的时间线条目”，本模块的清理永远不会按后缀通配或全量清除它。
 */
export function ensureForeignRecord(perf = globalThis.performance, options = {}) {
  const name = options.name || FOREIGN_NAME;
  const existing = countByName(perf, name);
  if (existing > 0) return { created: false, count: existing, name };

  const durationMs = options.durationMs ?? FOREIGN_RECORD.durationMs;
  const offsetMs = options.offsetMs ?? FOREIGN_RECORD.offsetMs;
  const base = typeof perf.now === 'function' ? perf.now() : 0;
  const start = base + offsetMs;
  const end = start + durationMs;

  try {
    perf.measure(name, {
      start,
      end,
      detail: { business: 'other', suffix: '/window', synthetic: true },
    });
  } catch {
    try {
      perf.measure(name);
    } catch {
      /* 忽略 */
    }
  }
  return { created: true, count: countByName(perf, name), name };
}

/** 读取当前性能时间线中与本实验相关的台账快照（值拷贝，不持有 Entry 引用）。 */
export function timelineLedger(perf = globalThis.performance) {
  let measures = [];
  let marks = [];
  try {
    measures = (perf.getEntriesByType?.('measure') ?? []).map((e) => ({
      name: e.name,
      startTime: roundMs(e.startTime, 3),
      duration: roundMs(e.duration, 6),
    }));
    marks = (perf.getEntriesByType?.('mark') ?? []).map((e) => ({
      name: e.name,
      startTime: roundMs(e.startTime, 3),
    }));
  } catch {
    /* 某些受限环境可能没有该 API */
  }
  return {
    measures,
    marks,
    ourChannelResidual: countByName(perf, OUR_CHANNEL),
    foreignCount: countByName(perf, FOREIGN_NAME),
  };
}

/**
 * 执行一个“帧界轮次”。
 *
 * @param {object} opts
 * @param {Performance} [opts.perf]  注入的 Performance（默认全局 performance；测试可传 FakePerformance）
 * @param {number} [opts.round=1]    轮次编号（仅写入 detail / 摘要）
 * @param {Array}  [opts.events]     标签开/关事件流（与 intervals 二选一，优先 events）
 * @param {Array}  [opts.intervals]  已给出的区间数组
 * @param {string} [opts.channel]    本轮度量通道名（默认 exposure/window）
 * @param {(ledger:object)=>void} [opts.onLedger] 测试钩子：在台账仍存活时拿到 WeakRef 目标
 * @returns {RoundSummary} 可序列化摘要；不包含内部明细台账与 PerformanceEntry 引用
 */
export function executeRound(options = {}) {
  const perf = options.perf ?? (typeof globalThis !== 'undefined' ? globalThis.performance : undefined);
  const round = options.round ?? 1;
  const channel = options.channel || OUR_CHANNEL;

  if (!perf) {
    throw new Error('executeRound 需要 Performance 接口（浏览器全局 performance 或注入的 FakePerformance）');
  }

  // 1) 还原本轮原始逐段记录。
  const warnings = [];
  let raw;
  if (Array.isArray(options.events)) {
    const built = intervalsFromEvents(options.events);
    raw = built.intervals;
    warnings.push(...built.warnings);
  } else if (Array.isArray(options.intervals)) {
    raw = options.intervals.map((iv) => ({ ...iv }));
  } else {
    throw new Error('executeRound 需要 events 或 intervals 之一');
  }

  // 2) 汇总：交集只计一次（纯函数核心）。
  const merged = mergeIntervals(raw);
  const totalMs = roundMs(merged.reduce((sum, iv) => sum + (iv.end - iv.start), 0));
  const emptyCount = raw.filter((iv) => Number(iv.end) <= Number(iv.start)).length;

  // 3) 内部明细台账（仅本函数作用域持有；返回的摘要不引用它，函数返回后即可回收）。
  const ledger = {
    round,
    channel,
    markNames: [],
    records: raw.map((iv, index) => ({
      index,
      label: iv.label ?? null,
      start: Number(iv.start),
      end: Number(iv.end),
      markStart: `s${index}`,
      markEnd: `e${index}`,
    })),
  };

  const optionsMode = supportsMeasureTimestamps(perf);
  const base = typeof perf.now === 'function' ? perf.now() : 0;

  // 4) 写入时间线：短标签边界标记 + 同名后缀通道度量（时长取合成毫秒映射值）。
  for (const rec of ledger.records) {
    const startTs = base + rec.start;
    const endTs = base + rec.end;
    ledger.markNames.push(rec.markStart, rec.markEnd);

    addMark(perf, rec.markStart, startTs, {
      round,
      phase: 'open',
      label: rec.label,
      syntheticMs: rec.start,
    });
    addMark(perf, rec.markEnd, endTs, {
      round,
      phase: 'close',
      label: rec.label,
      syntheticMs: rec.end,
    });
    addMeasure(
      perf,
      channel,
      rec.markStart,
      rec.markEnd,
      startTs,
      endTs,
      { round, index: rec.index, label: rec.label, start: rec.start, end: rec.end, synthetic: true },
      optionsMode,
    );
  }

  // 5) 清理前快照（拷贝原始值，供 UI/测试展示“本轮逐段条目”）。
  const beforeMeasureCount = countByName(perf, channel);
  const beforeMarkCount = ledger.markNames.reduce((n, name) => n + countByName(perf, name, 'mark'), 0);
  let snapshot = [];
  try {
    snapshot = (perf.getEntriesByName(channel) || []).map((e) => ({
      name: e.name,
      startTime: roundMs(Number(e.startTime), 3),
      duration: roundMs(Number(e.duration), 6),
    }));
  } catch {
    snapshot = [];
  }
  const foreignBefore = countByName(perf, FOREIGN_NAME);

  if (typeof options.onLedger === 'function') {
    try {
      options.onLedger(ledger);
    } catch {
      /* 测试钩子异常不影响主流程 */
    }
  }

  // 6) 汇总后精确清理：只删本轮通道名与本轮短标签名。
  try {
    if (typeof perf.clearMeasures === 'function') perf.clearMeasures(channel);
  } catch {
    /* ignore */
  }
  for (const name of ledger.markNames) {
    try {
      if (typeof perf.clearMarks === 'function') perf.clearMarks(name);
    } catch {
      /* ignore */
    }
  }

  // 7) 清理后核验残留与他业务记录。
  const afterMeasureResidual = countByName(perf, channel);
  const afterMarkResidual = ledger.markNames.reduce((n, name) => n + countByName(perf, name, 'mark'), 0);
  const foreignAfter = countByName(perf, FOREIGN_NAME);

  return {
    round,
    channel,
    rawCount: ledger.records.length,
    emptyCount,
    merged: merged.map((iv) => ({ start: iv.start, end: iv.end, length: roundMs(iv.end - iv.start) })),
    totalMs,
    warnings,
    timeline: {
      timestampMode: optionsMode ? 'synthetic-timestamps' : 'mark-pair-clock',
      beforeMeasureCount,
      beforeMarkCount,
      snapshot,
      clearedMarkNames: ledger.markNames.slice(),
      afterMeasureResidual,
      afterMarkResidual,
      foreignName: FOREIGN_NAME,
      foreignBefore,
      foreignAfter,
    },
    ok: afterMeasureResidual === 0 && afterMarkResidual === 0 && foreignAfter >= foreignBefore,
  };
}
