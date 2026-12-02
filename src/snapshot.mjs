/**
 * 外发无障碍控件快照构建器。
 *
 * 规则（依据题面）：
 *  1. 可读出名称的取值优先级：可用引用（按 references 引用顺序取第一个可用项）
 *     > 控件自身 name > 自身子树可见文字。
 *  2. 普通 hidden 节点不会进入外发快照，但可以被显式引用并为引用方供名。
 *  3. protected（保密）节点及其整棵子树：既不进入快照，也不能在任何引用路径上供名；
 *     一条引用链只要经过处于保密子树内的节点，该路径即不可用。
 *  4. 引用成环时跳过形成回边的这一条引用，同节点的其余引用继续照常解析。
 *  5. 输出只包含可导航的公开控件（非 hidden、非 protected 子树内），且只含
 *     连续编号 index、role 与读出的 name，不保留原树节点 id，因此不存在编号缺口。
 *
 * 输入节点结构（全部字段除 id 外均可省略）：
 *   {
 *     id: string,                 // 树内唯一标识
 *     role?: string,              // 控件角色；无 role 的节点只作为结构容器
 *     name?: string,              // 控件自身名称
 *     text?: string,              // 显示文字
 *     hidden?: boolean,           // 普通隐藏：不输出，但可被引用
 *     protected?: boolean,        // 保密标记：子树整体不供名、不输出
 *     references?: Array<string>, // 描述引用，按顺序取名
 *     children?: Array<Node>
 *   }
 */

/**
 * 建立 id -> 节点索引，并标注每个节点是否处于某个保密容器的子树内
 * （节点自身带 protected 标记也算）。
 *
 * @param {object} root 树的根节点
 * @returns {{nodes: Map<string, object>, inProtectedSubtree: Set<string>}}
 */
function indexTree(root) {
  const nodes = new Map();
  const inProtectedSubtree = new Set();

  const walk = (node, ancestorProtected) => {
    if (node === null || typeof node !== 'object') {
      throw new TypeError('树中的每个节点都必须是对象');
    }
    if (node.id === undefined || node.id === null) {
      throw new TypeError('每个节点都必须带有非空 id');
    }
    const id = String(node.id);
    if (nodes.has(id)) {
      throw new Error(`节点 id 重复: ${id}`);
    }
    nodes.set(id, node);

    const isProtected = ancestorProtected || node.protected === true;
    if (isProtected) {
      inProtectedSubtree.add(id);
    }
    for (const child of node.children ?? []) {
      walk(child, isProtected);
    }
  };

  walk(root, false);
  return { nodes, inProtectedSubtree };
}

/** 判断字符串是否为空白（null/undefined/纯空白都视为不可用）。 */
function isBlank(value) {
  return typeof value !== 'string' || value.trim() === '';
}

/**
 * 收集一棵子树中的可见显示文字：跳过 hidden 节点及其子树，
 * 跳过处于保密子树内的节点。
 *
 * 起点节点自身即使带 hidden 标记也计入自身 text —— 普通隐藏节点被显式引用时
 * 有权供名；hidden 只影响它在快照中的可见性，以及其后代分支的遍历。
 *
 * @param {object} startNode 子树起点
 * @param {Set<string>} inProtectedSubtree 保密子树内节点 id 集合
 * @returns {string[]} 按树顺序收集到的非空文字片段
 */
function collectSubtreeText(startNode, inProtectedSubtree) {
  const pieces = [];
  if (inProtectedSubtree.has(String(startNode.id))) {
    return pieces;
  }
  if (!isBlank(startNode.text)) {
    pieces.push(startNode.text.trim());
  }
  const walk = (node) => {
    if (inProtectedSubtree.has(String(node.id))) {
      return;
    }
    if (node.hidden === true) {
      return;
    }
    if (!isBlank(node.text)) {
      pieces.push(node.text.trim());
    }
    for (const child of node.children ?? []) {
      walk(child);
    }
  };
  for (const child of startNode.children ?? []) {
    walk(child);
  }
  return pieces;
}

/**
 * 解析任意节点的可读出名称（内部递归实现）。
 *
 * @param {object} node 待取名的节点
 * @param {Map<string, object>} nodes id -> 节点
 * @param {Set<string>} inProtectedSubtree 保密子树内节点 id 集合
 * @param {Set<string>} path 当前解析链上的节点 id，用于识别回边
 * @returns {string|null} 读出的名称；无任何可用来源时为 null
 */
function resolveNameRecursive(node, nodes, inProtectedSubtree, path) {
  const id = String(node.id);

  // 1) 按引用顺序取名，第一个可用引用即生效。
  for (const refIdRaw of node.references ?? []) {
    if (refIdRaw === undefined || refIdRaw === null) {
      continue;
    }
    const refId = String(refIdRaw);
    const target = nodes.get(refId);
    if (!target) {
      continue; // 悬空引用：不可用，尝试下一条。
    }
    // 回边：目标已经在当前解析链上，跳过这条引用，其余引用照常。
    if (path.has(refId)) {
      continue;
    }
    // 保密节点及其子树在任何引用路径上都不供名。
    if (inProtectedSubtree.has(refId)) {
      continue;
    }
    const nextPath = new Set(path);
    nextPath.add(id);
    const candidate = resolveNameRecursive(target, nodes, inProtectedSubtree, nextPath);
    if (candidate !== null) {
      return candidate;
    }
  }

  // 2) 自身名称优先于子树文字。
  if (!isBlank(node.name)) {
    return node.name.trim();
  }

  // 3) 子树可见文字（隐藏与保密内容均不得泄露）。
  const pieces = collectSubtreeText(node, inProtectedSubtree);
  return pieces.length > 0 ? pieces.join(' ') : null;
}

/**
 * 解析单个节点的可读出名称（公开 API，供需要单独取名的调用方使用）。
 *
 * @param {object} node 待取名的节点
 * @param {Map<string, object>} nodes 同棵树的 id 索引（由 indexTree 得到）
 * @param {Set<string>} inProtectedSubtree 保密子树集合（由 indexTree 得到）
 * @returns {string|null}
 */
export function resolveNodeName(node, nodes, inProtectedSubtree) {
  return resolveNameRecursive(node, nodes, inProtectedSubtree, new Set());
}

/**
 * 构建外发快照。
 *
 * @param {object} root 控件树根节点
 * @returns {{controls: Array<{index: number, role: string, name: string}>}}
 *   controls 按树的先序遍历排列；index 从 0 连续编号；
 *   没有任何可用名称的控件 name 为空字符串。
 */
export function buildSnapshot(root) {
  if (root === null || root === undefined || typeof root !== 'object') {
    throw new TypeError('root 必须是控件树节点对象');
  }

  const { nodes, inProtectedSubtree } = indexTree(root);
  const controls = [];

  const walk = (node) => {
    const id = String(node.id);
    // 保密子树整体裁剪：不输出，也不继续遍历。
    if (inProtectedSubtree.has(id)) {
      return;
    }
    // 普通隐藏节点不进入快照，其子树同样不输出（但仍可被显式引用供名）。
    if (node.hidden === true) {
      return;
    }
    if (typeof node.role === 'string' && node.role.length > 0) {
      const resolved = resolveNameRecursive(node, nodes, inProtectedSubtree, new Set());
      controls.push({
        index: controls.length,
        name: resolved ?? '',
        role: node.role,
      });
    }
    for (const child of node.children ?? []) {
      walk(child);
    }
  };

  walk(root);
  return { controls };
}

export { indexTree };
