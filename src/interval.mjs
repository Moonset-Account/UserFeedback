// 半开区间 [start, end) 的集合运算。
// 区间元素统一使用 epoch ms（绝对时间）。
// 带业务元数据的 piece 会在切割时保留原有额外字段（sources 等）。

function normalizeRange(range, field = 'range') {
  if (!range || typeof range !== 'object') {
    throw new Error(`${field} 必须是 { start, end }`);
  }
  const start = Number(range.start);
  const end = Number(range.end);
  if (!Number.isFinite(start) || !Number.isFinite(end)) {
    throw new Error(`${field} 的 start/end 必须是有限毫秒数（可用 ±Infinity 表示开放端）`);
  }
  if (start > end) throw new Error(`${field} 的 start 不能晚于 end`);
  return { start, end };
}

/** 合并相交或首尾相接（touching）的区间，返回全新的 { start, end } 数组。 */
export function mergeIntervals(intervals) {
  const sorted = (intervals ?? [])
    .map((i) => normalizeRange(i, 'interval'))
    .filter((i) => i.start < i.end)
    .sort((a, b) => (a.start - b.start) || (a.end - b.end));
  const out = [];
  for (const iv of sorted) {
    const last = out[out.length - 1];
    if (last && iv.start <= last.end) {
      if (iv.end > last.end) last.end = iv.end;
    } else {
      out.push({ start: iv.start, end: iv.end });
    }
  }
  return out;
}

/**
 * 用 cuts 从 subjects 中扣除。所有区间半开。
 * 返回切割后的新数组；每个保留片段保留 subject 的全部额外字段。
 */
export function subtractPieces(subjects, cuts) {
  const cutList = (cuts ?? [])
    .map((c) => normalizeRange(c, 'cut'))
    .filter((c) => c.start < c.end)
    .sort((a, b) => a.start - b.start);

  let current = (subjects ?? [])
    .map((p) => ({ ...p }))
    .filter((p) => Number.isFinite(p.start) && Number.isFinite(p.end) && p.start < p.end)
    .sort((a, b) => (a.start - b.start) || (a.end - b.end));

  for (const cut of cutList) {
    const next = [];
    for (const p of current) {
      // 不相交
      if (cut.end <= p.start || cut.start >= p.end) {
        next.push(p);
        continue;
      }
      // 切掉左侧一段
      if (cut.start > p.start) {
        next.push({ ...p, end: Math.min(cut.start, p.end) });
      }
      // 切掉右侧一段
      if (cut.end < p.end) {
        next.push({ ...p, start: Math.max(cut.end, p.start) });
      }
      // 完全包含时两个分支都不产出 -> 该片段被删除
    }
    current = next.filter((p) => p.start < p.end);
  }
  return current.sort((a, b) => (a.start - b.start) || (a.end - b.end));
}

/** subtractPieces 的纯 {start,end} 版本。 */
export function subtractIntervals(subjects, cuts) {
  return subtractPieces(
    (subjects ?? []).map((s) => ({ start: s.start, end: s.end })),
    cuts,
  ).map((p) => ({ start: p.start, end: p.end }));
}

/** 把片段裁剪到 range=[range.start ?? -Inf, range.end ?? +Inf) 内。 */
export function clipPieces(pieces, range) {
  const r = range ?? {};
  const lo = r.start === undefined || r.start === null ? -Infinity : Number(r.start);
  const hi = r.end === undefined || r.end === null ? Infinity : Number(r.end);
  return (pieces ?? [])
    .map((p) => {
      const start = Math.max(p.start, lo);
      const end = Math.min(p.end, hi);
      return { ...p, start, end };
    })
    .filter((p) => p.start < p.end)
    .sort((a, b) => (a.start - b.start) || (a.end - b.end));
}

/** 判断绝对时刻 u 是否落在半开区间内。 */
export function intervalContains(range, u) {
  return range.start <= u && u < range.end;
}

function sameSource(a, b) {
  return a.windowIndex === b.windowIndex && a.localDate === b.localDate;
}

/**
 * 合并带 sources 元数据的片段：相交/相接则合并并汇总来源。
 * 输出 { start, end, sources: [{ windowIndex, localDate, weekday, crossesMidnight }] }。
 */
export function mergePieces(pieces) {
  const sorted = (pieces ?? [])
    .filter((p) => p.start < p.end)
    .map((p) => ({
      start: p.start,
      end: p.end,
      sources: Array.isArray(p.sources) ? p.sources.map((s) => ({ ...s })) : [],
    }))
    .sort((a, b) => (a.start - b.start) || (a.end - b.end));

  const out = [];
  for (const p of sorted) {
    const last = out[out.length - 1];
    if (last && p.start <= last.end) {
      if (p.end > last.end) last.end = p.end;
      for (const s of p.sources) {
        if (!last.sources.some((x) => sameSource(x, s))) last.sources.push(s);
      }
    } else {
      out.push({ start: p.start, end: p.end, sources: p.sources });
    }
  }
  return out;
}
