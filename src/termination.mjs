// src/termination.mjs
//
// 终止性核查：网关把消息主题的首段（栈顶段名）按规则替换成 0~2 个新段，
// 其余主题段保持原序，随后在同一网关上继续匹配。
//
// 形式化：
//   配置 = (网关状态 q, 主题段序列 w)，规则形如 (q, a) -> (q', [b1, b2?])
//   一步改写：(q, a :: rest) -> (q', replacement ++ rest)
//   转发/丢弃状态是终止状态；一旦进入立即停止改写。
//
// 这是一个单符号弹出、至多两符号压入的下推系统。直接枚举配置可能因为
// 栈（主题层级）无限增长而永不结束，且即便从未出现两个完全相同的主题，
// 仍可能不终止。这里采用“帧摘要”不动点算法做完整判定：
//
//   R(q,a)：从 (q, [a]) 出发，最终弹空该帧时可达的非终止状态集合
//   T(q,a)：从 (q, [a]) 出发，是否存在某条路径进入转发/丢弃状态
//   D(q,a)：从 (q, [a]) 出发，是否存在一条无限路径（不终止）——最大不动点
//
// R/T 是有限状态空间上的最小不动点，D 是依赖图上的最大不动点
// （到达某个环即发散），因此判定是可判定且完备的。

export const DEFAULT_TERMINAL_STATES = Object.freeze(['forward', 'drop']);

const isNonEmptyString = (v) => typeof v === 'string' && v.length > 0;

// ---------------------------------------------------------------------------
// 输入校验与规整
// ---------------------------------------------------------------------------

function normalizeTopic(topic, fieldName, dictionary) {
  let segments;
  if (Array.isArray(topic)) {
    segments = topic.slice();
  } else if (isNonEmptyString(topic)) {
    segments = topic.split('/').filter((s) => s.length > 0);
  } else {
    throw new TypeError(`${fieldName} 必须是非空字符串或非空段数组`);
  }
  if (segments.length === 0) {
    throw new TypeError(`${fieldName} 不能为空主题`);
  }
  for (const seg of segments) {
    if (!isNonEmptyString(seg)) {
      throw new TypeError(`${fieldName} 中的段名必须是非空字符串`);
    }
    if (dictionary && !dictionary.has(seg)) {
      throw new RangeError(`${fieldName} 包含字典外段名: ${seg}`);
    }
  }
  return segments;
}

function validateAndNormalize(config = {}) {
  const { rules = [], startTopics = [] } = config;
  if (!Array.isArray(rules)) {
    throw new TypeError('rules 必须是数组');
  }
  if (!Array.isArray(startTopics) || startTopics.length === 0) {
    throw new TypeError('startTopics 必须是非空数组');
  }

  const terminalStates = new Set(
    config.terminalStates === undefined
      ? DEFAULT_TERMINAL_STATES
      : config.terminalStates
  );
  if (!(terminalStates.size >= 1)) {
    throw new TypeError('terminalStates 至少包含一个状态');
  }
  for (const s of terminalStates) {
    if (!isNonEmptyString(s)) {
      throw new TypeError('terminalStates 中的状态名必须是非空字符串');
    }
  }

  const rawDictionary = config.segmentDictionary ?? config.dictionary ?? [];
  if (!Array.isArray(rawDictionary) || rawDictionary.length === 0) {
    throw new TypeError('segmentDictionary 必须是非空数组');
  }
  const dictionary = new Set();
  for (const seg of rawDictionary) {
    if (!isNonEmptyString(seg)) {
      throw new TypeError('segmentDictionary 中的段名必须是非空字符串');
    }
    dictionary.add(seg);
  }

  const normalizedRules = [];
  const stateSet = new Set(terminalStates);
  rules.forEach((rule, idx) => {
    const where = `rules[${idx}]`;
    if (rule === null || typeof rule !== 'object') {
      throw new TypeError(`${where} 必须是对象`);
    }
    const state = rule.gatewayState ?? rule.state;
    const head = rule.headSegment ?? rule.head ?? rule.match;
    const nextState = rule.nextGatewayState ?? rule.nextState;
    const replacementRaw =
      rule.replacementSegments ?? rule.replacement ?? rule.replaceWith;

    if (!isNonEmptyString(state)) {
      throw new TypeError(`${where}.gatewayState 必须是非空字符串`);
    }
    if (!isNonEmptyString(head)) {
      throw new TypeError(`${where}.headSegment 必须是非空字符串`);
    }
    if (!isNonEmptyString(nextState)) {
      throw new TypeError(`${where}.nextGatewayState 必须是非空字符串`);
    }
    if (!dictionary.has(head)) {
      throw new RangeError(`${where}.headSegment 不在段名字典中: ${head}`);
    }
    let replacement;
    if (Array.isArray(replacementRaw)) {
      replacement = replacementRaw.slice();
    } else if (replacementRaw === undefined || replacementRaw === null) {
      replacement = [];
    } else if (isNonEmptyString(replacementRaw)) {
      replacement = replacementRaw.split('/').filter((s) => s.length > 0);
    } else {
      throw new TypeError(
        `${where}.replacementSegments 必须是 0~2 个段名的数组`
      );
    }
    if (replacement.length > 2) {
      throw new RangeError(
        `${where}.replacementSegments 最多只能包含 2 个段（题目规定替换为零到两个新段）`
      );
    }
    for (const seg of replacement) {
      if (!isNonEmptyString(seg)) {
        throw new TypeError(`${where}.replacementSegments 段名必须是非空字符串`);
      }
      if (!dictionary.has(seg)) {
        throw new RangeError(
          `${where}.replacementSegments 包含字典外段名: ${seg}`
        );
      }
    }
    stateSet.add(state);
    stateSet.add(nextState);
    normalizedRules.push({
      id: rule.id ?? `r${idx}`,
      state,
      head,
      nextState,
      replacement,
    });
  });

  // 起点主题先校验（保证字典/段名错误优先暴露），再校验 initialState
  const starts = startTopics.map((t, i) =>
    normalizeTopic(t, `startTopics[${i}]`, dictionary)
  );

  const ruleStates = [...stateSet].filter((s) => !terminalStates.has(s));
  const initialState = config.initialState ?? ruleStates[0];
  if (!isNonEmptyString(initialState)) {
    throw new RangeError(
      `initialState 必须是已知网关状态: ${String(initialState)}`
    );
  }
  // 显式给出的初始状态即使没有任何规则引用，也是合法的已知状态
  stateSet.add(initialState);
  if (terminalStates.has(initialState)) {
    throw new RangeError('initialState 不能是转发/丢弃等终止状态');
  }
  const nonTerminalStates = [...stateSet].filter((s) => !terminalStates.has(s));

  return {
    rules: normalizedRules,
    starts,
    dictionary,
    stateSet,
    terminalStates,
    nonTerminalStates,
    initialState,
  };
}

// ---------------------------------------------------------------------------
// 帧摘要不动点
// ---------------------------------------------------------------------------

function computeSummaries(input) {
  const { rules, nonTerminalStates, dictionary, terminalStates } = input;

  // 节点 = (非终止状态 q, 字典段 a)
  const nodes = [];
  const nodeId = new Map();
  for (const q of nonTerminalStates) {
    for (const a of dictionary) {
      const id = nodes.length;
      nodeId.set(`${q} ${a}`, id);
      nodes.push({ id, state: q, head: a });
    }
  }

  const rulesByNode = new Map(nodes.map((n) => [n.id, []]));
  for (const rule of rules) {
    if (terminalStates.has(rule.state)) continue; // 终止状态不会再触发规则
    const id = nodeId.get(`${rule.state} ${rule.head}`);
    if (id === undefined) continue; // 理论上不会发生，防御性处理
    rulesByNode.get(id).push(rule);
  }

  const n = nodes.length;
  // R：帧弹空后可达的非终止状态集合；T：是否能到达终止状态
  // S：是否存在某条分支在帧内卡死（既未进入终止状态也未正常弹空）
  const R = Array.from({ length: n }, () => new Set());
  const T = new Array(n).fill(false);
  const S = new Array(n).fill(false);
  // 基线：非终止状态下没有任何规则可用的帧，第一步就卡死
  for (const node of nodes) {
    if (rulesByNode.get(node.id).length === 0) S[node.id] = true;
  }
  // 发散依赖边：n -> m 表示“n 的某条路径的未来依赖 m 的处理”
  const edges = Array.from({ length: n }, () => []);

  // 评估一段替换序列 [b1, b2?] 在状态 q' 下的帧效应
  // 返回 { returns, terminal, stuck, deps }
  const evalReplacement = (qPrime, replacement) => {
    const returns = new Set();
    const flags = { terminal: false, stuck: false };
    const deps = [];

    const evalWord = (q, word) => {
      if (terminalStates.has(q)) {
        flags.terminal = true;
        return;
      }
      if (word.length === 0) {
        // 替换序列耗尽且停在非终止状态：本帧正常弹空，返回 q
        returns.add(q);
        return;
      }
      const [b, ...rest] = word;
      const child = nodeId.get(`${q} ${b}`);
      deps.push(child);
      // 子帧：终止 / 卡死
      if (T[child]) flags.terminal = true;
      if (S[child]) flags.stuck = true;
      // 子帧弹空后进入各返回状态，继续处理剩余段
      for (const q2 of R[child]) evalWord(q2, rest);
    };

    evalWord(qPrime, replacement);
    return {
      returns,
      terminal: flags.terminal,
      stuck: flags.stuck,
      deps: [...new Set(deps)],
    };
  };

  // 最小不动点：R/T/S 单调增长，状态空间有限
  let changed = true;
  while (changed) {
    changed = false;
    for (const node of nodes) {
      for (const rule of rulesByNode.get(node.id)) {
        const { returns, terminal, stuck, deps } = evalReplacement(
          rule.nextState,
          rule.replacement
        );
        if (terminal && !T[node.id]) {
          T[node.id] = true;
          changed = true;
        }
        if (stuck && !S[node.id]) {
          S[node.id] = true;
          changed = true;
        }
        for (const q of returns) {
          if (!R[node.id].has(q)) {
            R[node.id].add(q);
            changed = true;
          }
        }
        for (const dep of deps) {
          const meta = edges[node.id].find((e) => e.to === dep);
          if (meta) {
            if (!meta.rules.includes(rule.id)) meta.rules.push(rule.id);
          } else {
            edges[node.id].push({ to: dep, ruleId: rule.id, rules: [rule.id] });
          }
        }
      }
    }
  }

  // D 最大不动点：D(n) 初值 true（无依赖边的节点在第一轮被剔除），
  // 迭代删除“所有依赖边都指向已确认必终止节点”的节点，剩下的恰好是
  // 能在依赖图上走到环的节点，即存在无限路径的帧。
  const D = new Array(n).fill(true);
  let dropped = true;
  while (dropped) {
    dropped = false;
    for (let i = 0; i < n; i++) {
      if (!D[i]) continue;
      const liveEdge = edges[i].some((e) => D[e.to]);
      if (!liveEdge) {
        D[i] = false;
        dropped = true;
      }
    }
  }

  return { nodes, nodeId, rulesByNode, R, T, S, D, edges };
}

// ---------------------------------------------------------------------------
// 具体 BFS：为发散裁决生成“可展开的循环解释”
// ---------------------------------------------------------------------------

function configKey(state, stack) {
  return `${state}|${stack.join('/')}`;
}

function findConcreteGrowth(initialState, initialStack, rulesByNode, nodeId, nodes, terminalStates, cap = 4000) {
  // 迭代式 DFS。环检测依赖路径局部状态，因此不能对内部节点做全局记忆化
  // （环闭合点会被提前标记为已完成而短路）。分支爆炸由 cap 与帧环快速闭合控制：
  // 任何无限路径都必然在有限帧集合上闭合，环在很浅的深度就会被发现。
  //   同帧同栈长 => 精确重复(exact-repeat)
  //   同帧且祖先栈长更小 => 后缀保持的无限嵌套(suffix-growth)
  //   同帧但祖先栈长更大 => 外层弹空露出的内层子帧，不是循环
  let explored = 0;

  const root = {
    state: initialState,
    stack: initialStack.slice(),
    ancestors: [],
    trace: [],
    childIndex: 0,
    choices: undefined,
  };
  const callStack = [root];

  while (callStack.length > 0) {
    if (explored++ > cap) return null;
    const node = callStack[callStack.length - 1];

    if (node.choices === undefined) {
      const nid = nodeId.get(`${node.state} ${node.stack[0]}`);
      if (nid === undefined) {
        callStack.pop();
        continue;
      }

      const sameFrame = node.ancestors.filter((f) => f.nodeId === nid);
      const sameLen = sameFrame.find((f) => f.stackLen === node.stack.length);
      if (sameLen) {
        return {
          kind: 'exact-repeat',
          path: node.trace.slice(sameLen.splitAt),
          before: { state: sameLen.state, topic: sameLen.stack.join('/') },
          after: { state: node.state, topic: node.stack.join('/') },
          depthGain: 0,
        };
      }
      const longer = sameFrame.filter((f) => f.stackLen < node.stack.length);
      if (longer.length > 0) {
        const first = longer[0];
        return {
          kind: 'suffix-growth',
          path: node.trace.slice(first.splitAt),
          before: { state: first.state, topic: first.stack.join('/') },
          after: { state: node.state, topic: node.stack.join('/') },
          depthGain: node.stack.length - first.stackLen,
        };
      }

      const live = rulesByNode
        .get(nid)
        .filter((r) => !terminalStates.has(r.nextState)); // 终止转换不参与循环
      node.choices = live;
      node.nid = nid;
      node.frame = {
        nodeId: nid,
        state: node.state,
        stack: node.stack.slice(),
        stackLen: node.stack.length,
        splitAt: node.trace.length,
      };
    }

    if (node.childIndex >= node.choices.length) {
      callStack.pop();
      continue;
    }

    const rule = node.choices[node.childIndex++];
    const nextStack = [...rule.replacement, ...node.stack.slice(1)];
    if (nextStack.length === 0) continue; // 弹空结束，无帧可判

    const step = {
      ruleId: rule.id,
      state: rule.nextState,
      topic: nextStack.join('/'),
    };
    const childAncestors = node.ancestors
      .filter((f) => f.stackLen <= nextStack.length)
      .concat(node.frame.stackLen <= nextStack.length ? [node.frame] : []);

    callStack.push({
      state: rule.nextState,
      stack: nextStack,
      ancestors: childAncestors,
      trace: node.trace.concat(step),
      childIndex: 0,
      choices: undefined,
    });
  }

  return null;
}

function findCycleInDependencyGraph(edges, nodes, startNode) {
  const color = new Map(); // 0=white 1=gray 2=black
  const stack = [];
  const cycleEdge = { value: null };

  const dfs = (i) => {
    color.set(i, 1);
    stack.push(i);
    for (const e of edges[i]) {
      const c = color.get(e.to) ?? 0;
      if (c === 0) {
        if (dfs(e.to)) {
          cycleEdge.value = { from: i, ...e };
          return true;
        }
      } else if (c === 1) {
        cycleEdge.value = { from: i, ...e };
        return true;
      }
    }
    color.set(i, 2);
    stack.pop();
    return false;
  };

  dfs(startNode);
  if (!cycleEdge.value) return null;
  const { from, to, ruleId } = cycleEdge.value;
  const frame = stack.slice(stack.indexOf(to));
  return {
    frame: frame.map((id) => ({
      state: nodes[id].state,
      head: nodes[id].head,
      nodeId: id,
    })),
    closingRuleId: ruleId,
    edge: { from, to },
  };
}

function findConcreteStuck(initialState, initialStack, rulesByNode, nodeId, terminalStates, cap = 4000) {
  const startKey = configKey(initialState, initialStack);
  const queue = [{ state: initialState, stack: initialStack.slice() }];
  const seen = new Set([startKey]);
  // key -> { parentKey, ruleId, state, stack }
  const parent = new Map();
  let head = 0;

  while (head < queue.length && seen.size <= cap) {
    const cur = queue[head++];
    const [top, ...rest] = cur.stack;
    const nid = nodeId.get(`${cur.state} ${top}`);
    const applicable = nid === undefined ? [] : rulesByNode.get(nid);
    // 只保留非终止转换：进入转发/丢弃的分支是正常结束，不是卡死
    const live = applicable.filter((r) => !terminalStates.has(r.nextState));
    if (live.length === 0) {
      const trace = [];
      let key = configKey(cur.state, cur.stack);
      while (parent.has(key)) {
        const p = parent.get(key);
        trace.unshift({ ruleId: p.ruleId, state: p.state, topic: p.stack.join('/') });
        key = p.parentKey;
      }
      return { state: cur.state, topic: cur.stack.join('/'), path: trace };
    }
    for (const rule of live) {
      const nextStack = [...rule.replacement, ...rest];
      const key = configKey(rule.nextState, nextStack);
      if (seen.has(key)) continue;
      seen.add(key);
      parent.set(key, {
        parentKey: configKey(cur.state, cur.stack),
        ruleId: rule.id,
        state: rule.nextState,
        stack: nextStack,
      });
      queue.push({ state: rule.nextState, stack: nextStack });
    }
  }
  return null;
}

// ---------------------------------------------------------------------------
// 起点评估：对整条主题逐帧聚合所有分支
// ---------------------------------------------------------------------------

function evaluateStart(topic, initialState, summaries, input) {
  const { nodeId, R, T, S, D, rulesByNode, nodes, edges } = summaries;
  const { terminalStates } = input;

  // 帧结果缓存：同一 (q,a) 帧的分支结论只算一次
  const frameCache = new Map();

  const evalFrame = (state, head) => {
    const id = nodeId.get(`${state} ${head}`);
    if (id === undefined) {
      return { divergent: false, terminal: false, stuck: true, returns: [] };
    }
    if (frameCache.has(id)) return frameCache.get(id);

    let result;
    if (D[id]) {
      result = { divergent: true, nodeId: id };
    } else if (rulesByNode.get(id).length === 0) {
      // 非终止状态且无规则可用：卡死，既不转发也不丢弃
      result = { divergent: false, terminal: false, stuck: true, returns: [], nodeId: id };
    } else {
      // D 为假意味着不存在无限路径；T/S/R 覆盖全部有限分支
      result = {
        divergent: false,
        terminal: T[id],
        stuck: S[id],
        returns: [...R[id]],
        nodeId: id,
      };
    }
    frameCache.set(id, result);
    return result;
  };

  const evalWord = (state, word) => {
    if (terminalStates.has(state)) {
      return { divergent: false, terminal: true, stuck: false };
    }
    if (word.length === 0) {
      // 主题耗尽却停在非终止状态：没有转发也没有丢弃
      return { divergent: false, terminal: false, stuck: true };
    }
    const [head, ...rest] = word;
    const frame = evalFrame(state, head);
    if (frame.divergent || frame.stuck) {
      return { divergent: frame.divergent, terminal: false, stuck: frame.stuck, nodeId: frame.nodeId };
    }
    let terminal = frame.terminal === true;
    let stuck = false;
    for (const q of frame.returns) {
      const tail = evalWord(q, rest);
      if (tail.divergent) return { divergent: true, terminal: false, stuck: false, nodeId: tail.nodeId };
      if (tail.stuck) stuck = true;
      if (tail.terminal) terminal = true;
    }
    if (!terminal && !stuck) stuck = true; // 防御性兜底
    return { divergent: false, terminal, stuck };
  };

  const verdict = evalWord(initialState, topic);

  if (verdict.divergent) {
    const nodeId0 = verdict.nodeId;
    const concrete = findConcreteGrowth(
      nodes[nodeId0].state,
      [nodes[nodeId0].head],
      rulesByNode,
      nodeId,
      nodes,
      terminalStates
    );
    const abstract = findCycleInDependencyGraph(edges, nodes, nodeId0);
    return {
      verdict: 'non-terminating',
      publishable: false,
      reason: 'divergent',
      topic: topic.join('/'),
      loop: {
        abstractCycle: abstract,
        concreteExpansion: concrete,
        note: concrete
          ? concrete.kind === 'suffix-growth'
            ? '循环每次净增加主题层级；两个主题永不完全相同，但后缀保持不变，可无限重复。'
            : '存在完全重复的配置循环，可无限重复。'
          : '抽象依赖图存在环；具体展开受搜索上限限制未给出。',
      },
    };
  }

  if (verdict.stuck) {
    const stuckAt = findConcreteStuck(
      initialState,
      topic,
      rulesByNode,
      nodeId,
      terminalStates
    );
    return {
      verdict: 'non-terminating',
      publishable: false,
      reason: 'stuck',
      topic: topic.join('/'),
      stuckAt,
    };
  }

  return {
    verdict: 'terminating',
    publishable: true,
    reason: 'all-branches-terminal',
    topic: topic.join('/'),
  };
}

// ---------------------------------------------------------------------------
// 公开 API
// ---------------------------------------------------------------------------

/**
 * 规则发布前终止性核查。
 *
 * @param {object} config
 * @param {Array<object>} config.rules 规则列表，每条：
 *   { id?, gatewayState, headSegment, nextGatewayState, replacementSegments: string[0..2] }
 *   兼容别名：state/head/match/nextState/replacement/replaceWith；replacement 也可用 "a/b" 字符串
 * @param {string[]} config.segmentDictionary 有限段名字典（别名 dictionary）
 * @param {Array<string|string[]>} config.startTopics 允许的起始主题（"/" 分隔字符串或段数组）
 * @param {string} [config.initialState] 起始网关状态，缺省取第一个非终止状态
 * @param {string[]} [config.terminalStates] 终止状态，缺省 ['forward','drop']
 * @returns {{publishable:boolean, results:Array, summaries:object}}
 */
export function checkTermination(config) {
  const input = validateAndNormalize(config);
  const summaries = computeSummaries(input);

  const results = input.starts.map((topic) =>
    evaluateStart(topic, input.initialState, summaries, input)
  );

  return {
    publishable: results.every((r) => r.publishable),
    initialState: input.initialState,
    terminalStates: [...input.terminalStates],
    results,
    summaries: {
      nodeCount: summaries.nodes.length,
      divergentFrames: summaries.nodes
        .filter((n) => summaries.D[n.id])
        .map((n) => ({ state: n.state, head: n.head })),
    },
  };
}

export default checkTermination;
