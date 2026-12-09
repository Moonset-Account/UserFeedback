// naive.js
// 错误示范（仅用于回归对照，页面不会为其提供复制入口）：
// 按 tr.cells 的物理下标保留单元格，完全不理解 rowspan 占据的逻辑列。
//
// 在本题样例中，第二行因上一行组名 rowspan=2 挤占了物理位置，
// tr.cells 只剩 [内部标记, 读数] 两个节点：
//   物理下标 0 → 实际是逻辑第 2 列（内部标记，泄漏）
//   物理下标 2 → 不存在（输出空字段，行结构塌缩）
// “看起来只少了一格”，外发文本却能读到内部列标记。

export function naiveSanitizeByDomPosition(tableEl, keepDomIndexes = [0, 2]) {
  const lines = [];
  for (const tr of tableEl.rows) {
    const fields = keepDomIndexes.map((i) => {
      const cell = tr.cells[i];
      if (!cell) return '';
      const text = cell.innerText != null ? cell.innerText : cell.textContent;
      return String(text).trim();
    });
    lines.push(fields.join('\t'));
  }
  return lines.join('\n');
}
