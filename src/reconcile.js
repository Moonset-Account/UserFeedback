/**
 * src/reconcile.js
 * 纯 DOM 无关的 keyed 顺序对账算法。
 *
 * 给定当前 DOM 行的业务编号序列 currentIds 与目标顺序 desiredIds，
 * 用“从左到右修复错位”的方式算出最少的节点移动计划：
 * 在位置 i 上若当前节点不是目标节点，则把目标节点移动到当前位置 i 的节点之前。
 *
 * 对题面的“每轮仅一个候选 move-to-front”更新，该计划每轮恰好包含 1 次移动
 * （若该候选已在队首则为 0 次），不会像整表重建那样每轮插入全部行节点。
 */

/**
 * @param {string[]} currentIds 当前列表中从上到下的业务编号
 * @param {string[]} desiredIds 期望的最新顺序（业务编号）
 * @returns {{moves: Array<{id:string,index:number,movedFrom:number}>, next: string[]}}
 */
export function planMinimalReorder(currentIds, desiredIds) {
  if (currentIds.length !== desiredIds.length) {
    // 本场景行集合固定；长度不一致属于调用方错误，显式抛出而不是静默错序。
    throw new Error(
      `planMinimalReorder: 序列长度不一致 current=${currentIds.length} desired=${desiredIds.length}`,
    );
  }

  const currentSet = new Set(currentIds);
  for (const id of desiredIds) {
    if (!currentSet.has(id)) {
      throw new Error(`planMinimalReorder: 目标顺序包含当前列表中不存在的业务编号 ${id}`);
    }
  }

  const seq = currentIds.slice();
  const moves = [];

  for (let index = 0; index < desiredIds.length; index += 1) {
    const desiredId = desiredIds[index];
    if (seq[index] === desiredId) {
      continue;
    }
    const movedFrom = seq.indexOf(desiredId);
    if (movedFrom === -1) {
      throw new Error(`planMinimalReorder: 找不到待移动节点 ${desiredId}`);
    }
    // 等价于 DOM 操作 list.insertBefore(row(desiredId), list.children[index])
    seq.splice(movedFrom, 1);
    seq.splice(index, 0, desiredId);
    moves.push({ id: desiredId, index, movedFrom });
  }

  return { moves, next: seq };
}

/** 判断两个字符串序列是否逐元素相等。 */
export function sameOrder(a, b) {
  return a.length === b.length && a.every((id, i) => id === b[i]);
}
