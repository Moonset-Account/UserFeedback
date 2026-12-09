// data.js
// 合成试验记录：32 组、每组上下两行，组名（逻辑第 1 列）rowspan=2。
// 逻辑第 2 列为内部标记（私有），逻辑第 3 列为公开读数。
// 全部数据由固定种子的伪随机数生成，不含任何真实凭据或外部内容。

function mulberry32(seed) {
  let a = seed >>> 0;
  return function next() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export const SAMPLE_GROUP_COUNT = 32;
export const ROWS_PER_GROUP = 2;

/**
 * 生成 32 组成对行的表格模型（纯数据，可同时驱动真实 DOM 与 Node 测试）。
 * 物理结构：
 *   表头行：3 个普通单元格
 *   每组首行：[组名(rowspan=2), 内部标记, 读数]
 *   每组次行：              [内部标记, 读数]   ← 物理上只有 2 个节点
 */
export function buildSampleTableModel() {
  const rand = mulberry32(20261209);
  const rows = [
    {
      cells: [
        { text: '组名（逻辑第1列）', rowspan: 1, colspan: 1 },
        { text: '内部标记（逻辑第2列·私有）', rowspan: 1, colspan: 1 },
        { text: '读数（逻辑第3列）', rowspan: 1, colspan: 1 },
      ],
    },
  ];

  const expectedOutput = [['组名（逻辑第1列）', '读数（逻辑第3列）']];

  for (let g = 0; g < SAMPLE_GROUP_COUNT; g += 1) {
    const groupName = `G-${String(g + 1).padStart(2, '0')}`;
    const readingA = `${(20 + rand() * 10).toFixed(2)} mV`;
    const readingB = `${(20 + rand() * 10).toFixed(2)} mV`;
    const markerA = `内部-M${String(g * 2 + 1).padStart(3, '0')}`;
    const markerB = `内部-M${String(g * 2 + 2).padStart(3, '0')}`;

    rows.push({
      cells: [
        { text: groupName, rowspan: ROWS_PER_GROUP, colspan: 1 },
        { text: markerA, rowspan: 1, colspan: 1 },
        { text: readingA, rowspan: 1, colspan: 1 },
      ],
    });
    rows.push({
      cells: [
        { text: markerB, rowspan: 1, colspan: 1 },
        { text: readingB, rowspan: 1, colspan: 1 },
      ],
    });

    expectedOutput.push([groupName, readingA]);
    expectedOutput.push([groupName, readingB]);
  }

  return { rows, expectedOutput };
}

/**
 * 浏览器环境：把模型渲染为真实 table 元素（带原生 rowSpan/colSpan 属性）。
 */
export function renderModelToTableElement(model) {
  const table = document.createElement('table');
  table.id = 'internal-record-table';
  const tbody = document.createElement('tbody');
  table.appendChild(tbody);

  model.rows.forEach((row, r) => {
    const tr = document.createElement('tr');
    row.cells.forEach((cell) => {
      const tag = r === 0 ? 'th' : 'td';
      const el = document.createElement(tag);
      if (cell.rowspan > 1) el.rowSpan = cell.rowspan;
      if (cell.colspan > 1) el.colSpan = cell.colspan;
      el.textContent = cell.text;
      if (/内部-/.test(cell.text)) {
        el.dataset.private = 'true';
        el.classList.add('private-cell');
      }
      tr.appendChild(el);
    });
    tbody.appendChild(tr);
  });
  return table;
}
