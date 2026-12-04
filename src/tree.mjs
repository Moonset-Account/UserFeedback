// 资源树：节点 { id, parentId, name? }。支持森林（多个根），
// 结算时用量所在节点 -> 父节点 -> ... -> 根 的链路就是费率逐层回退顺序。

/**
 * 构建并校验资源树。
 * @param {Array<{id:string, parentId?:string|null, name?:string}>} resources
 * @returns {{
 *   nodes: Map<string, {id:string, parentId:string|null, name:string}>,
 *   chainOf: (id:string) => string[],
 *   pathOf: (id:string) => Array<{id:string,name:string}>,
 *   isInSubtree: (maybeDescendantId:string, ancestorId:string) => boolean
 * }}
 */
export function buildTree(resources) {
  if (!Array.isArray(resources)) throw new Error('resources 必须是数组');
  const nodes = new Map();

  for (const raw of resources) {
    if (!raw || typeof raw !== 'object') throw new Error('资源节点必须是对象');
    const id = raw.id;
    if (typeof id !== 'string' || id.trim() === '') {
      throw new Error(`资源节点缺少合法 id：${JSON.stringify(raw)}`);
    }
    if (nodes.has(id)) throw new Error(`资源 id 重复：${id}`);
    const parentId = raw.parentId === undefined ? null : raw.parentId;
    if (parentId !== null && (typeof parentId !== 'string' || parentId.trim() === '')) {
      throw new Error(`资源 ${id} 的 parentId 非法：${String(parentId)}`);
    }
    nodes.set(id, { id, parentId, name: typeof raw.name === 'string' && raw.name ? raw.name : id });
  }

  for (const node of nodes.values()) {
    if (node.parentId !== null && !nodes.has(node.parentId)) {
      throw new Error(`资源 ${node.id} 的父节点 ${node.parentId} 不存在`);
    }
  }

  // 环检测（同时保证 chain 一定终止）
  for (const id of nodes.keys()) {
    const seen = new Set();
    let cur = id;
    while (cur !== null) {
      if (seen.has(cur)) throw new Error(`资源树存在环：在 ${cur} 处回到已访问节点`);
      seen.add(cur);
      const node = nodes.get(cur);
      if (!node) throw new Error(`资源链路中节点 ${cur} 不存在`);
      cur = node.parentId;
    }
  }

  /** 从指定节点（含自身）沿 parentId 向上，返回最近 -> 根 的 id 数组。 */
  function chainOf(id) {
    if (!nodes.has(id)) throw new Error(`资源节点不存在：${id}`);
    const chain = [];
    const seen = new Set();
    let cur = id;
    while (cur !== null) {
      if (seen.has(cur)) throw new Error(`资源树存在环：${cur}`);
      seen.add(cur);
      chain.push(cur);
      cur = nodes.get(cur).parentId;
    }
    return chain;
  }

  /** 根 -> 指定节点 的展示路径。 */
  function pathOf(id) {
    return chainOf(id)
      .slice()
      .reverse()
      .map((pid) => ({ id: pid, name: nodes.get(pid).name }));
  }

  /** maybeDescendantId 是否等于 ancestorId 或位于其子树内。 */
  function isInSubtree(maybeDescendantId, ancestorId) {
    return chainOf(maybeDescendantId).includes(ancestorId);
  }

  return { nodes, chainOf, pathOf, isInSubtree };
}
