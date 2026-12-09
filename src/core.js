// src/core.js
// 复核节选核心逻辑：窗口并集 + 行级白名单读取，保证范围外原文不可能进入返回体。
// 纯 ES Module，无任何运行时依赖，可同时在浏览器与 Node 中运行。

/**
 * 计算单条诊断的可见窗口并做边界裁剪。
 * @param {number} line 命中行（1 起）
 * @param {number} radius 前后允许查看的行数（策略值为 1）
 * @param {number} maxLine 该单元总行数
 * @returns {[number, number]}
 */
export function clampWindow(line, radius, maxLine) {
  if (!Number.isInteger(line) || line < 1 || line > maxLine) {
    throw new Error(`非法命中行: line=${line}, maxLine=${maxLine}`);
  }
  if (!Number.isInteger(radius) || radius < 0) {
    throw new Error(`非法窗口距离: radius=${radius}`);
  }
  return [Math.max(1, line - radius), Math.min(maxLine, line + radius)];
}

/**
 * 合并窗口区间。重叠或首尾相接的区间合并；区间之间的间隙绝不被填补。
 * @param {Array<[number,number]>} ranges
 * @returns {Array<[number,number]>}
 */
export function mergeRanges(ranges) {
  const sorted = ranges
    .map((r) => [r[0], r[1]])
    .sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const merged = [];
  for (const [lo, hi] of sorted) {
    const last = merged[merged.length - 1];
    if (!last || lo > last[1] + 1) {
      merged.push([lo, hi]);
    } else {
      last[1] = Math.max(last[1], hi);
    }
  }
  return merged;
}

/**
 * 防御性读取：只允许取出白名单内的行；任何越界读取直接抛错，
 * 从代码路径上保证范围外原文无法被拼装进返回体。
 */
function readAllowedLine(source, lineNumber, allowedSet) {
  if (!allowedSet.has(lineNumber)) {
    throw new Error(`防御拦截：单元 ${source.unitId} 第 ${lineNumber} 行不在获准窗口内`);
  }
  const row = source.lines[lineNumber - 1];
  if (!row || row.line !== lineNumber) {
    throw new Error(`行索引完整性错误: unit=${source.unitId}, line=${lineNumber}`);
  }
  return { line: row.line, text: row.text };
}

/**
 * 生成一个工单的复核返回体。
 *
 * 输入：
 *   ticket      { id, diagnosticIds: string[] }  工单引用的诊断（可重复、可相邻）
 *   diagnostics 诊断数组，每条 { id, unitId, rule, line, column, message }
 *   sources     合成源码单元数组，每个 { unitId, name, lines: [{line,text}] }
 *   radius      窗口距离（策略固定 1，测试中可扫描其它值）
 *
 * 返回体只包含：
 *   - 白名单行的原文（窗口并集，去重，间隙行不出现）
 *   - 每个命中的单元 / 原始行 / 原始列 / 实际窗口（坐标保持原样，不重编号）
 */
export function reviewTicket({ ticket, diagnostics, sources, radius }) {
  if (!ticket || !Array.isArray(ticket.diagnosticIds)) {
    throw new Error('工单格式非法');
  }
  const diagById = new Map(diagnostics.map((d) => [d.id, d]));
  const sourceById = new Map(sources.map((s) => [s.unitId, s]));

  // 去重：同一诊断被相邻多条记录重复引用时只计一次，保持首次出现顺序。
  const seen = new Set();
  const selected = [];
  for (const id of ticket.diagnosticIds) {
    const d = diagById.get(id);
    if (!d) {
      throw new Error(`工单 ${ticket.id} 引用了不存在的诊断: ${id}`);
    }
    if (!sourceById.has(d.unitId)) {
      throw new Error(`诊断 ${id} 指向不存在的单元: ${d.unitId}`);
    }
    if (!seen.has(id)) {
      seen.add(id);
      const source = sourceById.get(d.unitId);
      if (
        !Number.isInteger(d.line) ||
        d.line < 1 ||
        d.line > source.lines.length
      ) {
        throw new Error(`诊断 ${id} 的命中行超出单元 ${d.unitId} 范围`);
      }
      if (!Number.isInteger(d.column) || d.column < 1) {
        throw new Error(`诊断 ${id} 的列号非法`);
      }
      selected.push(d);
    }
  }

  // 按单元分组计算窗口。
  const groups = new Map();
  for (const d of selected) {
    const source = sourceById.get(d.unitId);
    const window = clampWindow(d.line, radius, source.lines.length);
    if (!groups.has(d.unitId)) groups.set(d.unitId, []);
    groups.get(d.unitId).push({ diagnostic: d, window });
  }

  const units = [];
  let disclosedLineCount = 0;
  for (const unitId of [...groups.keys()].sort()) {
    const source = sourceById.get(unitId);
    const items = groups.get(unitId);
    const ranges = mergeRanges(items.map((i) => i.window));

    // 行级白名单：并集中允许出现的行号。
    const allowedSet = new Set();
    for (const [lo, hi] of ranges) {
      for (let l = lo; l <= hi; l += 1) allowedSet.add(l);
    }

    const lines = [];
    for (const [lo, hi] of ranges) {
      for (let l = lo; l <= hi; l += 1) {
        lines.push(readAllowedLine(source, l, allowedSet));
        disclosedLineCount += 1;
      }
    }
    units.push({ unitId: source.unitId, name: source.name, ranges, lines });
  }

  // 公开摘要：保留每个命中的单元与原始行列坐标。
  const hits = selected.map((d) => ({
    id: d.id,
    unitId: d.unitId,
    rule: d.rule,
    line: d.line,
    column: d.column,
    window: clampWindow(d.line, radius, sourceById.get(d.unitId).lines.length),
  }));

  return {
    ticketId: ticket.id,
    radius,
    units,
    hits,
    stats: {
      diagnosticCount: selected.length,
      referencedUnitCount: units.length,
      hitCount: hits.length,
      disclosedLineCount,
    },
  };
}
