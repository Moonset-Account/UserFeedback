// 法定条号保留 —— 纯函数核心（无 DOM 依赖，浏览器与 Node 共用）
//
// 题面规则落地：
// 1. 内部条目（internal: true）不进入公开模型，但仍占用法定序号轨迹；
//    后续可见条目必须保留其原始法定条号，而不是被浏览器连续重排。
// 2. 倒序清单（reversed: true）：每条相对上一条递减 1。
// 3. 指定起始值（start）：本层第一条的法定序号。
// 4. 中途重置条号（某条带 reset）：该条法定序号取 reset 值，其后继续按步长推进。
// 5. 嵌套清单独立编号：子层从自己的 start 起算，绝不向外层借号。
// 6. 内部条目连同其子树整体视为内部材料，不进入公开模型（本实现明确的防御规则）。

const MAX_NESTING_DEPTH = 64;

function safeInt(value) {
  return typeof value === 'number' && Number.isSafeInteger(value);
}

// 白名单式标准化：只提取约定字段，丢弃畸形条目与未知字段。
// seen 用于切断循环引用，depth 用于限制嵌套深度，防止恶意输入导致栈耗尽。
function normalizeItem(raw, seen, depth) {
  if (raw === null || typeof raw !== 'object' || Array.isArray(raw)) return null;
  if (seen.has(raw) || depth > MAX_NESTING_DEPTH) return null;
  seen.add(raw);

  const item = {
    text: typeof raw.text === 'string' ? raw.text : '',
    internal: raw.internal === true,
  };
  if (safeInt(raw.reset)) item.reset = raw.reset;
  if (safeInt(raw.start)) item.start = raw.start;
  if (raw.reversed === true) item.reversed = true;

  if (Array.isArray(raw.children)) {
    const children = [];
    for (const child of raw.children) {
      const normalized = normalizeItem(child, seen, depth + 1);
      if (normalized) children.push(normalized);
    }
    if (children.length > 0) item.children = children;
  }
  return item;
}

export function normalizeSpec(input) {
  const source = input !== null && typeof input === 'object' && !Array.isArray(input) ? input : {};
  const seen = new WeakSet();
  const spec = {
    start: safeInt(source.start) ? source.start : 1,
    reversed: source.reversed === true,
    items: [],
  };
  if (!Array.isArray(source.items)) return spec;
  for (const raw of source.items) {
    const item = normalizeItem(raw, seen, 1);
    if (item) spec.items.push(item);
  }
  return spec;
}

// 计算单层：trace 为含内部条目在内的完整法定序号轨迹；nodes 为仅含可见条目的渲染模型。
// 前置不变量：items 来自 normalizeSpec，环引用与重复对象已被 WeakSet 去重，且深度受限，
// 因此本函数无需再次做环检测。
function buildLevel(items, start, reversed) {
  const trace = [];
  const nodes = [];
  let current;

  for (const raw of items) {
    let ordinal;
    if (raw.reset !== undefined) {
      ordinal = raw.reset; // 中途重置条号（显式判断，兼容 0）
    } else if (current === undefined) {
      ordinal = start; // 指定起始值
    } else {
      ordinal = current + (reversed ? -1 : 1); // 正序 +1 / 倒序 -1
    }
    current = ordinal;
    trace.push(ordinal);

    if (raw.internal !== true) {
      const node = { text: raw.text, value: ordinal };
      if (Array.isArray(raw.children) && raw.children.length > 0) {
        const childReversed = raw.reversed === true;
        const childResult = buildLevel(
          raw.children,
          raw.start !== undefined ? raw.start : 1,
          childReversed,
        );
        if (childResult.nodes.length > 0) {
          node.children = childResult.nodes;
          node.childReversed = childReversed;
        }
      }
      nodes.push(node);
    }
  }
  return { trace, nodes };
}

function countNodes(nodes) {
  let total = 0;
  for (const node of nodes) {
    total += 1;
    if (Array.isArray(node.children)) total += countNodes(node.children);
  }
  return total;
}

// 对外主入口：返回最小化的公开渲染模型（不含 internal 标记或任何内部条文文字）。
export function buildLegalList(input) {
  const spec = normalizeSpec(input);
  const { nodes } = buildLevel(spec.items, spec.start, spec.reversed);
  return {
    start: spec.start,
    reversed: spec.reversed,
    total: spec.items.length,
    visibleCount: countNodes(nodes),
    items: nodes,
  };
}

// 核验辅助：返回含内部条目在内的完整序号轨迹（仅用于本地复核，不参与渲染）。
export function traceOrdinals(input) {
  const spec = normalizeSpec(input);

  const walk = (items, start, reversed) => {
    const { trace } = buildLevel(items, start, reversed);
    return trace.map((ordinal, index) => {
      const raw = items[index];
      return {
        ordinal,
        internal: raw.internal === true,
        text: raw.text,
        children: Array.isArray(raw.children)
          ? walk(raw.children, raw.start !== undefined ? raw.start : 1, raw.reversed === true)
          : [],
      };
    });
  };

  return walk(spec.items, spec.start, spec.reversed);
}
