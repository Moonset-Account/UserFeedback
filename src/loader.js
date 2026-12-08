// loader.js — 单元定位表的懒加载与诊断解析（浏览器 / Node 共用，零依赖）。
//
// 数据最小化约束：一次访问中，只有真正出现诊断的单元才允许打开其定位表；
// 清单索引（manifest）不属于单元定位表，加载它不计入打开数。
// 回归目标：样例中只有 gamma 一个单元报错时，打开数必须是 1，而不是 4。

import { resolvePosition } from "./locator.js";

/**
 * 创建带计数的定位表加载器。fetchJson(url) 由宿主注入
 * （浏览器用 fetch，Node 测试/核验用 fs 读取），便于统计与替换。
 */
export function createTableLoader(fetchJson) {
  const cache = new Map();
  const openedUrls = [];
  return {
    open: async function (url) {
      if (!cache.has(url)) {
        const table = await fetchJson(url);
        cache.set(url, table);
        openedUrls.push(url);
      }
      return cache.get(url);
    },
    openCount: function () { return openedUrls.length; },
    openedUrls: function () { return openedUrls.slice(); }
  };
}

/**
 * 解析一组诊断：先用 manifest 索引定位到单元，再只为涉及的单元
 * 各打开一次定位表，恢复单元名、原始行列与原始源码行文本。
 * 结果顺序与输入诊断顺序一致。
 */
export async function resolveDiagnostics(manifest, diagnostics, loader) {
  const byMap = new Map(); // mapUrl -> { section, items: [{ diag, index, pos }] }
  const results = new Array(diagnostics.length);
  diagnostics.forEach(function (d, index) {
    const pos = resolvePosition(manifest, d.line, d.column);
    if (pos.kind === "unit") {
      const key = pos.section.map;
      if (!byMap.has(key)) byMap.set(key, { section: pos.section, items: [] });
      byMap.get(key).items.push({ diag: d, index: index, pos: pos });
    } else {
      results[index] = {
        diagnostic: d,
        status: pos.kind, // "gap" | "invalid"：不打开任何定位表
        unit: null
      };
    }
  });
  for (const entry of byMap.values()) {
    const table = await loader.open(entry.section.map);
    for (let k = 0; k < entry.items.length; k += 1) {
      const item = entry.items[k];
      const origLine = item.pos.line;
      const origColumn = item.pos.column + (table.columnOffset || 0);
      results[item.index] = {
        diagnostic: item.diag,
        status: "ok",
        unit: item.pos.unit,
        line: origLine,
        column: origColumn,
        source: table.sources[0],
        sourceText: table.lines[origLine - 1] || ""
      };
    }
  }
  return results;
}
