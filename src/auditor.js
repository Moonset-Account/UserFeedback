// src/auditor.js
// 独立审计：不引用 core.js 的任何函数，按策略从原始诊断重新推导允许集合，
// 核对返回体是否多披露（extraDisclosedLines）、是否夹带范围外原文、
// 摘要坐标是否保持原始行列。审计器是防御性数据最小化的独立验收方。

function independentExpected(diagnostics, sources, radius) {
  const byUnit = new Map();
  const diagById = new Map(diagnostics.map((d) => [d.id, d]));
  const maxLine = new Map(sources.map((s) => [s.unitId, s.lines.length]));

  for (const d of diagnostics) {
    if (!byUnit.has(d.unitId)) byUnit.set(d.unitId, []);
    const lo = Math.max(1, d.line - radius);
    const hi = Math.min(maxLine.get(d.unitId), d.line + radius);
    byUnit.get(d.unitId).push([lo, hi]);
  }

  const expected = new Map();
  for (const [unitId, ranges] of byUnit) {
    const merged = ranges
      .slice()
      .sort((a, b) => a[0] - b[0] || a[1] - b[1])
      .reduce((acc, [lo, hi]) => {
        const last = acc[acc.length - 1];
        if (!last || lo > last[1] + 1) acc.push([lo, hi]);
        else last[1] = Math.max(last[1], hi);
        return acc;
      }, []);
    const set = new Set();
    for (const [lo, hi] of merged) for (let l = lo; l <= hi; l += 1) set.add(l);
    expected.set(unitId, { ranges: merged, set });
  }
  return { expected, diagById };
}

/**
 * 审计一份复核返回体。
 * @returns {{ pass: boolean, extraDisclosedLines: number, violations: string[] }}
 */
export function auditResponse({ response, diagnostics, sources, radius }) {
  const violations = [];
  // 只审计本返回体实际涉及的诊断（工单所选），空工单则期望集合为空。
  const selectedIds = new Set(response.hits.map((h) => h.id));
  const selectedDiagnostics = diagnostics.filter((d) => selectedIds.has(d.id));
  for (const id of selectedIds) {
    if (!diagnostics.some((d) => d.id === id)) {
      violations.push(`摘要含未知诊断: ${id}`);
    }
  }
  const { expected, diagById } = independentExpected(selectedDiagnostics, sources, radius);
  const textByUnit = new Map(
    sources.map((s) => [
      s.unitId,
      new Map(s.lines.map((row) => [row.line, row.text])),
    ])
  );

  let extra = 0;
  let actualCount = 0;

  // 1) 每个单元的披露行必须严格等于窗口并集。
  const responseUnits = new Map(response.units.map((u) => [u.unitId, u]));
  for (const [unitId, exp] of expected) {
    const unit = responseUnits.get(unitId);
    if (!unit) {
      violations.push(`缺少应出现的单元: ${unitId}`);
      continue;
    }
    const actual = new Set();
    for (const row of unit.lines) {
      actual.add(row.line);
      actualCount += 1;
      if (!exp.set.has(row.line)) extra += 1;
    }
    for (const lineNo of exp.set) {
      if (!actual.has(lineNo)) violations.push(`${unitId} 缺少获准行 L${lineNo}`);
    }
    if (unit.ranges.length !== exp.ranges.length) {
      violations.push(`${unitId} 区间数不一致: 实际 ${unit.ranges.length} / 期望 ${exp.ranges.length}`);
    }

    // 2) 范围外原文字符串不得出现在返回体任何位置（全文扫描）。
    const serialized = JSON.stringify(unit);
    for (const [lineNo, text] of textByUnit.get(unitId)) {
      if (!exp.set.has(lineNo) && serialized.includes(text)) {
        violations.push(`${unitId} L${lineNo} 的范围外原文进入了返回体`);
      }
    }
    // 3) 披露文本必须与源行逐字一致，且行号不重排。
    unit.lines.forEach((row, idx) => {
      if (row.text !== textByUnit.get(unitId).get(row.line)) {
        violations.push(`${unitId} L${row.line} 文本与源行不一致`);
      }
      if (idx > 0 && row.line <= unit.lines[idx - 1].line) {
        violations.push(`${unitId} 行序异常于 L${row.line}`);
      }
    });
  }

  for (const unitId of responseUnits.keys()) {
    if (!expected.has(unitId)) violations.push(`返回体出现未获准单元: ${unitId}`);
  }

  // 4) 摘要必须保留每个命中的单元与原始行列（不重编号）。
  if (response.hits.length !== selectedIds.size) {
    violations.push('摘要命中数与去重后的诊断数不一致');
  }
  for (const h of response.hits) {
    const d = diagById.get(h.id);
    if (!d) {
      violations.push(`摘要含未知诊断: ${h.id}`);
      continue;
    }
    if (h.unitId !== d.unitId || h.line !== d.line || h.column !== d.column) {
      violations.push(`摘要坐标被改动: ${h.id}`);
    }
    const srcMax = sources.find((s) => s.unitId === d.unitId).lines.length;
    const wLo = Math.max(1, d.line - radius);
    const wHi = Math.min(srcMax, d.line + radius);
    if (h.window[0] !== wLo || h.window[1] !== wHi) {
      violations.push(`摘要窗口错误: ${h.id}`);
    }
  }

  // 5) 统计自洽。
  if (response.stats.disclosedLineCount !== actualCount) {
    violations.push('disclosedLineCount 与实际披露行数不一致');
  }

  return {
    pass: violations.length === 0 && extra === 0,
    extraDisclosedLines: extra,
    disclosedLineCount: actualCount,
    violations,
  };
}
