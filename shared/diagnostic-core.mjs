// 内部诊断端核心逻辑（同构、无 DOM 依赖，Node 测试与浏览器页面共用）。
//
// 正确归属原则（题面核心）：
//   1) 每条报告只按【自身携带的 fp】选择对应版本的定位资料；
//   2) 资料内部再用 完整线程入口 + 真实生成行号 定位；
//   3) 绝不回退到“最新构建”的全局同名索引 —— 那正是把旧版 A 的
//      同行错误归给最新稿 B（原稿乙）的串版 bug；
//   4) 只加载报告中出现过的指纹对应的资料，字节预算硬上限 2048。

import { createWireReport, pickWireReport } from './report-schema.mjs';

// 核心算法自带的键与预算常量（刻意不 import fixture-constants，
// 使公开页的模块图不会传递加载含内部资料路径的常量文件）。
export const LOCATION_BUDGET = Object.freeze({
  perMapMaxBytes: 1024,
  totalMaxBytes: 2048,
});

export function rowKey(entry, line) {
  return `${entry}#${line}`;
}

export function reportKey(report) {
  return `${report.fp}\u0000${report.entry}\u0000${report.line}`;
}

/**
 * 把磁盘上的定位资料归一化为内部长键结构。
 * 兼容紧凑短键夹具：{ fp, d, f, rows:[{e,l,n,s}] }
 * 与完整长键：{ fingerprint, draftId, draftFile, entries:[{entry,generatedLine,draftLine,symbol}] }
 * @param {object} raw 解析后的 JSON
 * @param {number} [bytes] 实际响应字节数（arrayBuffer.byteLength / Content-Length）
 */
export function normalizeLocationMap(raw, bytes = null) {
  if (!raw || typeof raw !== 'object') throw new Error('location map must be a JSON object');
  const fp = raw.fp ?? raw.fingerprint;
  if (typeof fp !== 'string' || fp.length === 0) throw new Error('location map missing fp/fingerprint');
  const draftId = raw.draftId ?? raw.d ?? null;
  const draftLabel = raw.draftLabel ?? null;
  const draftFile = raw.draftFile ?? raw.f ?? null;
  const rawRows = raw.rows ?? raw.entries ?? [];
  if (!Array.isArray(rawRows)) throw new Error(`location map ${fp} rows must be an array`);
  const entries = rawRows.map((r) => ({
    entry: r.entry ?? r.e,
    generatedLine: Number(r.generatedLine ?? r.l),
    draftId: r.draftId ?? draftId,
    draftLabel: r.draftLabel ?? draftLabel,
    draftFile: r.draftFile ?? draftFile,
    draftLine: Number(r.draftLine ?? r.n),
    symbol: r.symbol ?? r.s ?? null,
  }));
  return { fp, bytes, draftId, draftLabel, draftFile, entries, raw };
}

/**
 * 把已加载的定位资料数组建成按指纹隔离的索引。
 * 接受已归一化结构或原始 JSON（自动 normalizeLocationMap）。
 * @param {Array} maps
 */
export function indexMaps(maps) {
  const byFp = new Map();
  for (const map of maps) {
    // 调用方传入解析后的地图 JSON（可附带 bytes）；短键/长键均由归一化处理。
    const normalized = normalizeLocationMap(map, map?.bytes ?? null);
    const rowIndex = new Map();
    for (const row of normalized.entries) {
      const key = rowKey(row.entry, Number(row.generatedLine));
      if (rowIndex.has(key)) {
        throw new Error(`duplicate location row in map ${normalized.fp}: ${key}`);
      }
      rowIndex.set(key, row);
    }
    byFp.set(normalized.fp, {
      fp: normalized.fp,
      bytes: Number.isInteger(normalized.bytes) ? normalized.bytes : null,
      rowIndex,
      normalized,
    });
  }
  return byFp;
}

/**
 * 计算回放需要加载哪些指纹的资料（按首次出现顺序，去重）。
 * 这是“按需取资料、合计 ≤2KiB”的加载计划。
 */
export function planMapLoads(records) {
  const fps = [];
  const seen = new Set();
  for (const raw of records) {
    const picked = pickWireReport(raw);
    if (!picked.ok) continue;
    const fp = picked.report.fp;
    if (!seen.has(fp)) {
      seen.add(fp);
      fps.push(fp);
    }
  }
  return fps;
}

/**
 * 去重 + 乱序回放的主入口。输入是 37 条原始记录（数组顺序即到达顺序，
 * 允许乱序与重复投递）。输出每条到达记录的归属结果与汇总。
 *
 * @param {object} args
 * @param {Array} args.records 原始报告数组（应为 {fp,entry,line} 三元组）
 * @param {Map} args.mapIndex indexMaps() 的结果
 * @param {'fingerprint-isolated'|'latest-fallback'} [args.mode]
 *        正确模式 vs 题面所述错误对照模式（始终用 latestFp 的表兜底）
 * @param {string} [args.latestFp] 错误对照模式使用的“最新构建”指纹
 */
export function replayBatch({ records, mapIndex, mode = 'fingerprint-isolated', latestFp = null }) {
  const arrivals = [];
  const invalid = [];
  const groupByKey = new Map();

  records.forEach((raw, index) => {
    const picked = pickWireReport(raw);
    if (!picked.ok) {
      invalid.push({ index, reasons: picked.issues, raw: JSON.stringify(raw)?.slice(0, 200) });
      arrivals.push({ index, valid: false, reasons: picked.issues, attribution: null });
      return;
    }
    const report = picked.report;
    const key = reportKey(report);
    let group = groupByKey.get(key);
    if (!group) {
      group = { key, report, firstIndex: index, deliveryCount: 0 };
      groupByKey.set(key, group);
    }
    group.deliveryCount += 1;

    const attribution =
      mode === 'latest-fallback'
        ? attributeWithLatestFallback(report, mapIndex, latestFp)
        : attributeIsolated(report, mapIndex);

    arrivals.push({
      index,
      valid: true,
      report,
      key,
      firstIndex: group.firstIndex,
      isDuplicate: index !== group.firstIndex && group.deliveryCount > 1 ? undefined : false,
      deliveryOrdinal: group.deliveryCount,
      attribution,
    });
  });

  // 重新标记重复：firstIndex 早于当前 index 即重复投递（上面的占位逻辑简化处理）。
  for (const a of arrivals) {
    if (!a.valid) continue;
    a.isDuplicate = a.index !== a.firstIndex;
  }

  const uniqueGroups = [...groupByKey.values()];
  const uniqueAttributions = uniqueGroups.map((g) => ({
    report: g.report,
    firstIndex: g.firstIndex,
    deliveryCount: g.deliveryCount,
    attribution:
      mode === 'latest-fallback'
        ? attributeWithLatestFallback(g.report, mapIndex, latestFp)
        : attributeIsolated(g.report, mapIndex),
  }));

  const summary = buildSummary(arrivals, uniqueAttributions, mode);
  const fingerprintPlan = planMapLoads(records);

  return {
    mode,
    total: records.length,
    validCount: arrivals.filter((a) => a.valid).length,
    invalid,
    uniqueCount: uniqueGroups.length,
    duplicateDeliveries: records.length - invalid.length - uniqueGroups.length,
    arrivals,
    uniqueAttributions,
    fingerprintPlan,
    summary,
  };
}

/** 正确归属：只查报告自身指纹对应的资料。 */
export function attributeIsolated(report, mapIndex) {
  const map = mapIndex.get(report.fp);
  if (!map) {
    return {
      status: 'unknown_fingerprint',
      reportFp: report.fp,
      mapFp: null,
      resolved: false,
      crossVersion: false,
      message: `未找到指纹 ${report.fp} 对应的定位资料；不得回退到其他版本`,
    };
  }
  const row = map.rowIndex.get(rowKey(report.entry, report.line));
  if (!row) {
    return {
      status: 'unmapped_location',
      reportFp: report.fp,
      mapFp: map.fp,
      resolved: false,
      crossVersion: false,
      message: `${report.entry}#${report.line} 在 ${map.fp} 的资料中无定位行`,
    };
  }
  return {
    status: 'resolved',
    reportFp: report.fp,
    mapFp: map.fp,
    resolved: true,
    crossVersion: map.fp !== report.fp,
    draftId: row.draftId,
    draftLabel: row.draftLabel ?? null,
    draftFile: row.draftFile ?? null,
    draftLine: row.draftLine,
    symbol: row.symbol ?? null,
    message: `归属 ${row.draftId} ${row.draftFile ?? ''}:${row.draftLine}`,
  };
}

/**
 * 错误对照（仅用于诊断页演示与测试断言）：无视报告指纹，
 * 一律用“最新构建”的同名+同行索引。旧版 A 的 42 行会被误归给最新稿乙。
 */
export function attributeWithLatestFallback(report, mapIndex, latestFp) {
  const targetFp = latestFp ?? [...mapIndex.keys()].at(-1);
  const map = mapIndex.get(targetFp);
  if (!map) {
    return {
      status: 'unknown_latest_map',
      reportFp: report.fp,
      mapFp: null,
      resolved: false,
      crossVersion: false,
      message: `最新构建 ${targetFp} 资料缺失`,
    };
  }
  const row = map.rowIndex.get(rowKey(report.entry, report.line));
  if (!row) {
    return {
      status: 'unmapped_location_in_latest',
      reportFp: report.fp,
      mapFp: map.fp,
      resolved: false,
      crossVersion: map.fp !== report.fp,
      message: `最新版 ${map.fp} 中没有 ${report.entry}#${report.line}`,
    };
  }
  return {
    status: 'resolved_but_cross_version',
    reportFp: report.fp,
    mapFp: map.fp,
    resolved: true,
    crossVersion: map.fp !== report.fp,
    draftId: row.draftId,
    draftLabel: row.draftLabel ?? null,
    draftFile: row.draftFile ?? null,
    draftLine: row.draftLine,
    symbol: row.symbol ?? null,
    message:
      map.fp !== report.fp
        ? `串版：报告指纹 ${report.fp} 被最新版 ${map.fp} 的同名行覆盖 → ${row.draftId}`
        : `归属 ${row.draftId} ${row.draftFile ?? ''}:${row.draftLine}`,
  };
}

function buildSummary(arrivals, uniqueAttributions, mode) {
  const byFp = {};
  let resolved = 0;
  let unresolved = 0;
  const crossVersion = [];
  for (const item of uniqueAttributions) {
    const fp = item.report.fp;
    byFp[fp] ??= { uniqueReports: 0, resolved: 0, unresolved: 0, draftIds: new Set() };
    byFp[fp].uniqueReports += 1;
    const a = item.attribution;
    if (a.resolved) {
      resolved += 1;
      byFp[fp].resolved += 1;
      byFp[fp].draftIds.add(a.draftId);
    } else {
      unresolved += 1;
      byFp[fp].unresolved += 1;
    }
    if (a.crossVersion) {
      crossVersion.push({ fp, entry: item.report.entry, line: item.report.line, usedMapFp: a.mapFp, draftId: a.draftId });
    }
  }
  const byFpPlain = Object.fromEntries(
    Object.entries(byFp).map(([fp, v]) => [fp, { ...v, draftIds: [...v.draftIds] }]),
  );
  return { mode, uniqueResolved: resolved, uniqueUnresolved: unresolved, byFp: byFpPlain, crossVersion };
}

/** 资料字节预算核验：每份 ≤1024，合计 ≤2048。 */
export function auditLocationBytes(loadedMaps) {
  const perMap = loadedMaps.map((m) => ({ fp: m.fp, bytes: m.bytes }));
  const totalBytes = perMap.reduce((sum, m) => sum + (Number.isInteger(m.bytes) ? m.bytes : 0), 0);
  const violations = [];
  for (const m of perMap) {
    if (!Number.isInteger(m.bytes) || m.bytes < 0) violations.push(`${m.fp}: 无效字节数 ${m.bytes}`);
    else if (m.bytes > LOCATION_BUDGET.perMapMaxBytes) {
      violations.push(`${m.fp}: 单份 ${m.bytes} > ${LOCATION_BUDGET.perMapMaxBytes} 字节`);
    }
  }
  if (totalBytes > LOCATION_BUDGET.totalMaxBytes) {
    violations.push(`合计 ${totalBytes} > ${LOCATION_BUDGET.totalMaxBytes} 字节预算`);
  }
  return {
    mapCount: perMap.length,
    perMap,
    totalBytes,
    perMapLimit: LOCATION_BUDGET.perMapMaxBytes,
    totalLimit: LOCATION_BUDGET.totalMaxBytes,
    withinBudget: violations.length === 0,
    violations,
  };
}

/** 从 ErrorEvent / 异常堆栈中提取真实生成行号（浏览器事件优先用 lineno）。 */
export function lineFromErrorEvent(event, fallback) {
  if (event && Number.isInteger(event.lineno) && event.lineno >= 1) return event.lineno;
  return fallback;
}

const STACK_LINE_RE = /([^/\s:]+\.bundle\.js):(\d+)(?::\d+)?/;

/** 从主线程脚本异常堆栈中解析生成行号，解析失败时回退到约定行并由调用方记录。 */
export function parseGeneratedLineFromStack(error, bundleFileName, fallback) {
  const stack = error?.stack ? String(error.stack) : '';
  const lines = stack.split('\n');
  for (const line of lines) {
    if (bundleFileName && !line.includes(bundleFileName)) continue;
    const match = line.match(STACK_LINE_RE);
    if (match) return { line: Number(match[2]), source: 'stack' };
  }
  for (const line of lines) {
    const match = line.match(STACK_LINE_RE);
    if (match) return { line: Number(match[2]), source: 'stack-any' };
  }
  return { line: fallback, source: 'fallback' };
}

// 便于测试与 UI 直接构造合法报告。
export { createWireReport };
