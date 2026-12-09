/**
 * ruler-layout.js —— 方向感知的整数像素分配模型（无 DOM 依赖）
 *
 * 题面核心约束：
 *  - 刻度（列）宽度不能有半个像素：所有列宽均为非负整数 CSS px；
 *  - 127px 分给 7 列时，127 = 7*18 + 1，多出的 1px 必须在“阅读起点”；
 *  - ltr 的阅读起点在物理左侧，rtl 的阅读起点在物理右侧。
 *
 * 本文件同时被浏览器（<script type="module">）与 Node 测试（node:test）复用，
 * 是整个制作台唯一的宽度真相来源（single source of truth）。
 */

export const DIRECTIONS = Object.freeze({ LTR: 'ltr', RTL: 'rtl' });

/**
 * 校验并归一化阅读方向。
 * @param {'ltr'|'rtl'} dir
 * @returns {'ltr'|'rtl'}
 */
export function normalizeDirection(dir) {
  if (dir === 'ltr' || dir === 'rtl') return dir;
  throw new Error(`未知阅读方向 ${JSON.stringify(dir)}：只接受 'ltr' | 'rtl'`);
}

/**
 * 把 totalPx 个整数像素分配给 columns 列。
 *
 * 分配规则（余数前置到阅读起点）：
 *   base = floor(totalPx / columns)
 *   rem  = totalPx - base * columns        （0 <= rem < columns）
 *   阅读顺序前 rem 列宽度为 base + 1，其余为 base。
 *
 * 返回数组按“阅读顺序（起点 → 终点）”排列，而不是物理左右顺序：
 *   - ltr：数组下标 0 对应物理最左列；
 *   - rtl：数组下标 0 对应物理最右列（阅读起点）。
 *
 * @param {number} totalPx 标尺实际宽度（非负整数）
 * @param {number} columns 列数（正整数，题面取 5 或 7，模型支持任意正整数）
 * @param {'ltr'|'rtl'} [dir]
 * @returns {number[]} 每列整数宽度，长度 columns，求和严格等于 totalPx
 */
export function distributeWidths(totalPx, columns, dir = DIRECTIONS.LTR) {
  if (!Number.isInteger(columns) || columns <= 0) {
    throw new Error(`columns 必须是正整数，收到 ${String(columns)}`);
  }
  if (!Number.isInteger(totalPx) || totalPx < 0) {
    throw new Error(`totalPx 必须是非负整数像素，收到 ${String(totalPx)}`);
  }
  normalizeDirection(dir);

  const base = Math.floor(totalPx / columns);
  const remainder = totalPx - base * columns;

  const widths = new Array(columns).fill(base);
  for (let k = 0; k < remainder; k += 1) widths[k] = base + 1;
  return widths;
}

/**
 * 计算每一列在物理坐标系中的几何位置。
 *
 * 物理坐标系：标尺物理左缘为 0，向右为正，单位 CSS px（整数）。
 * 每个返回项：
 *   readingIndex  阅读顺序下标（0 = 阅读起点侧第一列，即拿到余数像素的列）
 *   width         该列整数宽度
 *   physicalLeft  列盒左缘物理 x
 *   physicalRight 列盒右缘物理 x
 *   startEdgeX    该列“阅读起点侧边线”锚点的物理 x
 *                 （ltr = 列左缘；rtl = 列右缘）
 *
 * @returns {Array<{readingIndex:number,width:number,physicalLeft:number,physicalRight:number,startEdgeX:number}>}
 */
export function physicalColumns(totalPx, columns, dir = DIRECTIONS.LTR) {
  normalizeDirection(dir);
  const widths = distributeWidths(totalPx, columns, dir);
  const result = [];
  let before = 0; // 阅读顺序上位于本列之前的列宽之和

  for (let k = 0; k < widths.length; k += 1) {
    const width = widths[k];
    let physicalLeft;
    let physicalRight;
    let startEdgeX;

    if (dir === DIRECTIONS.LTR) {
      // 阅读起点在物理左：第 k 列从 before 处开始，起点边线在其左缘。
      physicalLeft = before;
      physicalRight = before + width;
      startEdgeX = before;
    } else {
      // 阅读起点在物理右：阅读顺序第 0 列贴物理右缘。
      // 本列右缘（inline-start 边）坐标 = total - before；左缘再减去列宽。
      physicalRight = totalPx - before;
      physicalLeft = physicalRight - width;
      startEdgeX = physicalRight;
    }

    result.push({ readingIndex: k, width, physicalLeft, physicalRight, startEdgeX });
    before += width;
  }

  return result;
}

/**
 * 断言一组物理列模型严格铺满 [0, totalPx]：无重叠、无缝隙、边界均为整数。
 * 供测试与运行时核验复用；返回 { ok, failures }。
 */
export function checkTiling(totalPx, columns, dir) {
  const failures = [];
  const cols = physicalColumns(totalPx, columns, dir);
  if (cols.length !== columns) failures.push(`列数 ${cols.length} != ${columns}`);

  for (const c of cols) {
    if (![c.width, c.physicalLeft, c.physicalRight, c.startEdgeX].every(Number.isInteger)) {
      failures.push(`R${c.readingIndex} 存在非整数坐标`);
    }
    if (c.physicalRight - c.physicalLeft !== c.width) {
      failures.push(`R${c.readingIndex} 物理宽度与分配宽度不一致`);
    }
    if (c.physicalLeft < 0 || c.physicalRight > totalPx) {
      failures.push(`R${c.readingIndex} 越出标尺 [0, ${totalPx}]`);
    }
  }

  // 正宽列按物理左缘排序后必须无重叠、无缝隙地铺满 [0, totalPx]。
  // 零宽列（仅当 totalPx < columns 时出现）是退化点，全部落在铺满区间的端点上，
  // 不参与面积拼接，也不允许制造缝隙。
  const positive = cols.filter((c) => c.width > 0).sort((a, b) => a.physicalLeft - b.physicalLeft);
  let cursor = 0;
  for (const c of positive) {
    if (c.physicalLeft !== cursor) {
      failures.push(
        `物理拼接在 x=${cursor} 处断裂：R${c.readingIndex} 左缘=${c.physicalLeft}（方向 ${dir}）`,
      );
    }
    cursor = c.physicalRight;
  }
  if (cursor !== totalPx) failures.push(`正宽列拼接终点 ${cursor} != 实际宽度 ${totalPx}`);

  for (const c of cols) {
    if (c.width === 0 && (c.physicalLeft !== c.physicalRight ||
      (c.physicalLeft !== 0 && c.physicalLeft !== totalPx))) {
      failures.push(`零宽列 R${c.readingIndex} 退化点异常：[${c.physicalLeft}, ${c.physicalRight}]`);
    }
  }

  // 余数像素必须在阅读起点：阅读下标 0 的列宽应为 base+1（若 remainder>0）。
  const widths = distributeWidths(totalPx, columns, dir);
  const base = Math.floor(totalPx / columns);
  const rem = totalPx - base * columns;
  widths.forEach((w, k) => {
    const expected = base + (k < rem ? 1 : 0);
    if (w !== expected) failures.push(`阅读顺序第 ${k} 列宽度 ${w} != 期望 ${expected}`);
  });

  return { ok: failures.length === 0, failures, columns: cols };
}
