// tests/cross-check-helpers.mjs
//
// 交叉验证共享工具：可复现 PRNG 与独立的朴素参考实现（迭代 DFS，
// 路径局部环检测，不引用 src/ 的任何摘要/不动点逻辑）。
export const TERMINAL = ['forward', 'drop'];

export const keyOf = (state, stack) => `${state}|${stack.join('/')}`;

// 可复现的简单 PRNG（mulberry32）
export function makeRng(seed) {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// 朴素参考实现：迭代 DFS，路径局部环检测（不做全局记忆化，避免环闭合被短路）。
// 环判定只在当前路径的活动祖先帧（栈长 <= 当前栈长）上进行：
//   同帧同栈长 => 精确重复；同帧且祖先栈长更小 => 无限嵌套（增长环）；
//   同帧但祖先栈长更大 => 外层弹空露出的内层子帧，不是循环。
// 分类优先级：发散证据 > 可达卡死叶子 > 全部分支终止。
export function referenceDecide(rules, initialState, start, budget = 4000) {
  const byKey = new Map();
  for (const r of rules) {
    const k = `${r.gatewayState}|${r.headSegment}`;
    if (!byKey.has(k)) byKey.set(k, []);
    byKey.get(k).push(r);
  }

  const startKey = keyOf(initialState, start);
  const stuckLeaves = [];
  let growthEvidence = false;
  let repeatEvidence = false;
  let exhausted = false;
  let explored = 0;

  const root = {
    state: initialState,
    stack: start.slice(),
    ancestors: [],
    childIndex: 0,
    choices: null,
  };
  const callStack = [root];

  while (callStack.length > 0) {
    if (growthEvidence || repeatEvidence) break;
    if (explored++ > budget) {
      exhausted = true;
      break;
    }
    const node = callStack[callStack.length - 1];

    if (node.choices === null) {
      if (keyOf(node.state, node.stack) === startKey && callStack.length > 1) {
        repeatEvidence = true;
        break;
      }
      const frame = `${node.state}|${node.stack[0]}`;
      const sameFrame = node.ancestors.filter((f) => f.frame === frame);
      if (sameFrame.some((f) => f.stackLen === node.stack.length)) {
        repeatEvidence = true;
        break;
      }
      if (sameFrame.some((f) => f.stackLen < node.stack.length)) {
        growthEvidence = true;
        break;
      }

      const all = byKey.get(`${node.state}|${node.stack[0]}`) ?? [];
      const live = all.filter((r) => !TERMINAL.includes(r.nextGatewayState));
      if (live.length === 0) {
        if (all.length === 0) stuckLeaves.push({ state: node.state, stack: node.stack });
        callStack.pop();
        continue;
      }
      node.choices = live;
      node.self = { frame, stackLen: node.stack.length };
    }

    if (node.childIndex >= node.choices.length) {
      callStack.pop();
      continue;
    }

    const rule = node.choices[node.childIndex++];
    const nextStack = [...rule.replacementSegments, ...node.stack.slice(1)];
    if (nextStack.length === 0) {
      // 弹空停在非终止状态：既不转发也不丢弃
      stuckLeaves.push({ state: rule.nextGatewayState, stack: [] });
      continue;
    }
    const self = { frame: `${node.state}|${node.stack[0]}`, stackLen: node.stack.length };
    const childAncestors = node.ancestors
      .filter((f) => f.stackLen <= nextStack.length)
      .concat(self.stackLen <= nextStack.length ? [self] : []);
    callStack.push({
      state: rule.nextGatewayState,
      stack: nextStack,
      ancestors: childAncestors,
      childIndex: 0,
      choices: null,
    });
  }

  if (growthEvidence || repeatEvidence || exhausted) return 'divergent';
  if (stuckLeaves.length > 0) return 'stuck';
  return 'terminating';
}
