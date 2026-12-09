// src/legacy.js
// 旧版节选生成器（缺陷参考实现，仅用于本地回归演示）。
//
// 缺陷：把同一单元内第一条到最后一条窗口的整段跨度全部返回，
// 窗口之间的间隙行也被当作上下文带出 —— 这正是题面所述
// “节选多带出了九行未获准查看的原文” 的根因。
// 本文件不被生产路径调用，仅用于测试中验证审计器能拦截该缺陷。

export function reviewTicketLegacy({ ticket, diagnostics, sources, radius }) {
  const diagById = new Map(diagnostics.map((d) => [d.id, d]));
  const sourceById = new Map(sources.map((s) => [s.unitId, s]));

  const selected = [];
  const seen = new Set();
  for (const id of ticket.diagnosticIds) {
    const d = diagById.get(id);
    if (d && !seen.has(id)) {
      seen.add(id);
      selected.push(d);
    }
  }

  const groups = new Map();
  for (const d of selected) {
    if (!groups.has(d.unitId)) groups.set(d.unitId, []);
    groups.get(d.unitId).push(d);
  }

  const units = [];
  for (const unitId of [...groups.keys()].sort()) {
    const source = sourceById.get(unitId);
    const maxLine = source.lines.length;
    const windows = selected
      .filter((d) => d.unitId === unitId)
      .map((d) => [Math.max(1, d.line - radius), Math.min(maxLine, d.line + radius)]);
    const first = Math.min(...windows.map((w) => w[0]));
    const last = Math.max(...windows.map((w) => w[1]));

    // 缺陷所在：直接填满 [first, last]，间隙行被泄露。
    const lines = [];
    for (let l = first; l <= last; l += 1) {
      lines.push({ line: l, text: source.lines[l - 1].text });
    }
    units.push({ unitId, name: source.name, ranges: [[first, last]], lines });
  }

  const hits = selected.map((d) => ({
    id: d.id,
    unitId: d.unitId,
    rule: d.rule,
    line: d.line,
    column: d.column,
    window: [
      Math.max(1, d.line - radius),
      Math.min(sourceById.get(d.unitId).lines.length, d.line + radius),
    ],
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
      disclosedLineCount: units.reduce((n, u) => n + u.lines.length, 0),
    },
  };
}
