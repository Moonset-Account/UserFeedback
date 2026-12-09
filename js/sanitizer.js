// sanitizer.js
// 核心净化逻辑：依据“逻辑列”而不是 DOM 物理位置保留单元格。
//
// 背景：HTML 表格中带 rowspan 的单元格会占据后续行的物理槽位，
// 导致续行的 tr.cells 数量变少、物理下标整体前移。直接按
// “第几个 DOM 单元格”删除会把内部列误留下来（见 naive.js）。
//
// 本模块先用网格占用图还原每个单元格覆盖的逻辑坐标 (row, col)，
// 再按允许的逻辑列集合输出，从根本上消除物理位置歧义。

export const DEFAULT_PRIVATE_PATTERN = /内部-|PRIVATE|SECRET/i;

function normalizeCell(raw) {
  return {
    text: String(raw && raw.text != null ? raw.text : ''),
    rowspan: Math.max(1, Number(raw && raw.rowspan) || 1),
    colspan: Math.max(1, Number(raw && raw.colspan) || 1),
  };
}

function escapeTsvField(text) {
  // 外发文本采用 TSV；制表符/换行只能作为结构分隔符，
  // 单元格内部若出现同类字符一律压成空格，保证字段数不被注入打乱。
  return String(text).replace(/[\t\r\n]+/g, ' ').trim();
}

/**
 * 统计文本中的私有标记数量（诊断层；结构裁剪才是主控制手段）。
 */
export function countMarkers(text, pattern = DEFAULT_PRIVATE_PATTERN) {
  const flags = String(pattern.flags || '').replace(/g/g, '') + 'g';
  const globalPattern = new RegExp(pattern.source, flags);
  return (String(text).match(globalPattern) || []).length;
}

/**
 * 纯数据模型净化（不依赖 DOM，Node 与浏览器共用）。
 *
 * @param {{rows: Array<{cells: Array<{text:string, rowspan?:number, colspan?:number}>}>}} model
 * @param {number[]} allowedLogicalColumns 允许保留的逻辑列下标（0 起）
 * @param {object} [options]
 * @param {boolean} [options.fillMerged=true] 续行是否向下填充跨行单元格文本
 * @param {boolean} [options.trim=true] 是否去除字段首尾空白
 * @returns {{rows: string[][], tsv:string, allowedColumns:number[],
 *            retainedCellCount:number, droppedCellCount:number,
 *            sourceMarkerCount:number, outgoingMarkerCount:number,
 *            privatePattern:RegExp}}
 */
export function sanitizeTableModel(model, allowedLogicalColumns, options = {}) {
  const fillMerged = options.fillMerged !== false;
  const trim = options.trim !== false;
  const privatePattern = options.privatePattern || DEFAULT_PRIVATE_PATTERN;
  const allowed = [...new Set(allowedLogicalColumns.map(Number))].sort((a, b) => a - b);
  const sourceRows = (model && model.rows) || [];

  // 1) 构建网格占用图：grid[r][c] 指向覆盖该逻辑坐标的单元格条目。
  const grid = [];
  const entries = [];

  sourceRows.forEach((row, r) => {
    if (!grid[r]) grid[r] = [];
    let cursor = 0;
    for (const rawCell of row.cells) {
      const cell = normalizeCell(rawCell);
      while (grid[r][cursor] !== undefined) cursor += 1; // 跳过上方 rowspan 占据的槽位
      const startCol = cursor;
      const entry = {
        text: trim ? cell.text.trim() : cell.text,
        originRow: r,
        originCol: startCol,
        rowSpan: cell.rowspan,
        colSpan: cell.colspan,
      };
      for (let rr = r; rr < r + entry.rowSpan; rr += 1) {
        if (!grid[rr]) grid[rr] = [];
        for (let cc = startCol; cc < startCol + entry.colSpan; cc += 1) {
          grid[rr][cc] = entry;
        }
      }
      entries.push(entry);
      cursor = startCol + entry.colSpan;
    }
  });

  // 2) 标记每个原始单元格是否“整格都落在允许列内”。
  //    只要横跨任一禁止逻辑列，整格剔除（安全默认，不做拆分猜测）。
  let sourceMarkerCount = 0;
  let retainedCellCount = 0;
  let droppedCellCount = 0;
  for (const entry of entries) {
    sourceMarkerCount += countMarkers(entry.text, privatePattern);
    let fullyAllowed = true;
    for (let cc = entry.originCol; cc < entry.originCol + entry.colSpan; cc += 1) {
      if (!allowed.includes(cc)) {
        fullyAllowed = false;
        break;
      }
    }
    entry.fullyAllowed = fullyAllowed;
    if (fullyAllowed) retainedCellCount += 1;
    else droppedCellCount += 1;
  }

  // 3) 每个物理源行对应一个输出行，仅取允许的逻辑列；
  //    跨行单元格在续行按 fillMerged 决定是否向下填充，保证上下两行仍可辨认。
  const outputRows = sourceRows.map((_, r) =>
    allowed.map((col) => {
      const entry = grid[r] && grid[r][col];
      if (!entry || !entry.fullyAllowed) return '';
      if (entry.originRow === r) return entry.text;
      return fillMerged ? entry.text : '';
    })
  );

  const tsv = outputRows.map((fields) => fields.map(escapeTsvField).join('\t')).join('\n');

  return {
    rows: outputRows,
    tsv,
    allowedColumns: allowed,
    retainedCellCount,
    droppedCellCount,
    sourceMarkerCount,
    outgoingMarkerCount: countMarkers(tsv, privatePattern),
    privatePattern,
  };
}

/**
 * 从真实（或同接口的模拟）table 元素读取模型。
 * 仅依赖标准 HTMLTableElement API：rows / cells / rowSpan / colSpan / innerText。
 */
export function tableElementToModel(tableEl) {
  const rows = [];
  for (const tr of tableEl.rows) {
    const cells = [];
    for (const td of tr.cells) {
      const text = td.innerText != null ? td.innerText : td.textContent;
      cells.push({
        text,
        rowspan: td.rowSpan || 1,
        colspan: td.colSpan || 1,
      });
    }
    rows.push({ cells });
  }
  return { rows };
}

/**
 * DOM 入口：读取 table 元素 → 模型净化 → 附带外发标记诊断。
 * 返回内容只包含字符串与计数，不持有任何源 DOM 节点引用。
 */
export function sanitizeTableElement(tableEl, allowedLogicalColumns, options = {}) {
  const model = tableElementToModel(tableEl);
  const result = sanitizeTableModel(model, allowedLogicalColumns, options);
  return result;
}
