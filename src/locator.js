// locator.js — 拼接资源的内部定位核心逻辑（浏览器 / Node 共用，零依赖）。
//
// 布局模型：
//   四个独立编译单元按顺序拼接成一个 bundle，单元之间隔着 gap 个空行。
//   清单（manifest）只保存轻量索引：每个单元的起始行 offset.line（1 基）、
//   行数 lineCount、以及指向“单元定位表”的 URL。单元定位表（含原始源码行）
//   是重数据，必须按需懒加载。
//
// 边界规则（半开区间语义）：
//   单元覆盖行区间 [offset.line, offset.line + lineCount - 1]（含两端）。
//   单元之间的空行不属于任何单元，映射结果为 kind: "gap"。
//   后段首行恰好是 offset.line，必须映射回本段第 1 行，不得落入相邻单元。

/** 由单元内容、顺序与空行数计算布局（构建与测试共用的唯一事实来源）。 */
export function computeLayout(unitContents, order, gaps) {
  if (order.length < 1) throw new Error("order 不能为空");
  if (gaps.length !== order.length - 1) {
    throw new Error("gaps 长度必须等于 order 长度减 1");
  }
  const sections = [];
  const bundleLines = [];
  let line = 1;
  order.forEach(function (name, i) {
    if (!unitContents.has(name)) throw new Error("未知单元: " + name);
    const gap = gaps[i];
    if (i < order.length - 1 && (!Number.isInteger(gap) || gap < 0)) {
      throw new Error("gap 必须是非负整数: " + gap);
    }
    const text = unitContents.get(name);
    const lines = text.split("\n");
    lines.forEach(function (ln, idx) {
      if (ln.trim() === "") {
        throw new Error("单元 " + name + " 第 " + (idx + 1) + " 行为空行，扫描式基准将产生歧义");
      }
    });
    sections.push({
      unit: name,
      offset: { line: line, column: 0 },
      lineCount: lines.length,
      map: "maps/" + name + ".locmap.json"
    });
    for (let k = 0; k < lines.length; k += 1) bundleLines.push(lines[k]);
    if (i < order.length - 1) {
      for (let g = 0; g < gap; g += 1) bundleLines.push("");
      line += lines.length + gap;
    }
  });
  return { sections: sections, bundleText: bundleLines.join("\n") };
}

/** 在有序 sections 中二分查找某一行所属的单元；找不到（空行区/越界）返回 null。 */
export function findSection(manifest, line) {
  const sections = manifest.sections;
  let lo = 0;
  let hi = sections.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const s = sections[mid];
    const start = s.offset.line;
    const end = s.offset.line + s.lineCount - 1; // 含端点：末行仍属本段
    if (line < start) hi = mid - 1;
    else if (line > end) lo = mid + 1;
    else return s;
  }
  return null;
}

/**
 * 把 bundle 内的 (line, column) 还原为单元名 + 原始行列。
 * 返回 { kind: "unit", unit, line, column, section }
 *    或 { kind: "gap" }（落在段间空行或文件首尾之外）
 *    或 { kind: "invalid" }（非法输入，防御性处理）。
 */
export function resolvePosition(manifest, line, column) {
  if (!Number.isInteger(line) || line < 1 || !Number.isInteger(column) || column < 1) {
    return { kind: "invalid" };
  }
  const s = findSection(manifest, line);
  if (!s) return { kind: "gap" };
  return {
    kind: "unit",
    unit: s.unit,
    line: line - s.offset.line + 1,
    column: column - (s.offset.column || 0),
    section: s
  };
}

/**
 * 独立的地面真值：不依赖 manifest，直接扫描 bundle 文本，
 * 用每个单元首行的 `// unit: <name>` 标记注释推断每一行的归属。
 * 返回数组（下标 = bundle 行号 - 1），元素为 { unit, line } 或 null（空行）。
 * 用于在浏览器自检与测试中交叉核对 manifest 映射，避免循环论证。
 */
export function attributeByScan(bundleText) {
  const marker = /^\/\/ unit: ([A-Za-z0-9_-]+)\b/;
  const lines = bundleText.split("\n");
  const out = new Array(lines.length);
  let current = null;
  let lineInUnit = 0;
  for (let i = 0; i < lines.length; i += 1) {
    const m = marker.exec(lines[i]);
    if (m) {
      current = m[1];
      lineInUnit = 1;
      out[i] = { unit: current, line: lineInUnit };
    } else if (lines[i].trim() === "") {
      out[i] = null; // 段间空行，不归属任何单元
    } else {
      lineInUnit += 1;
      out[i] = current === null ? null : { unit: current, line: lineInUnit };
    }
  }
  return out;
}

/**
 * 全量交叉核对：对 bundle 的每一行，比较 manifest 映射与扫描真值。
 * 返回不一致项数组（空数组 = 完全一致）。
 */
export function crossCheck(manifest, bundleText) {
  const truth = attributeByScan(bundleText);
  const mismatches = [];
  for (let i = 0; i < truth.length; i += 1) {
    const pos = resolvePosition(manifest, i + 1, 1);
    const t = truth[i];
    if (t === null) {
      if (pos.kind !== "gap") {
        mismatches.push({ line: i + 1, expected: "gap", actual: pos.kind + ":" + (pos.unit || "") });
      }
    } else if (pos.kind !== "unit" || pos.unit !== t.unit || pos.line !== t.line) {
      mismatches.push({
        line: i + 1,
        expected: t.unit + ":" + t.line,
        actual: pos.kind === "unit" ? pos.unit + ":" + pos.line : pos.kind
      });
    }
  }
  return mismatches;
}
