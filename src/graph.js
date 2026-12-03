import {
  canonicalJson,
  normalizeAddress,
  domainOf,
  sha256Hex,
} from './util.js';

/**
 * 稳定的机器可读原因码。业务拒绝统一返回这些 code；
 * 调用方（账号系统）据此决定停用因素、提示用户或走重新验证流程。
 */
export const Reason = Object.freeze({
  // 发起挑战阶段
  INVALID_REQUEST: 'INVALID_REQUEST',
  ALIAS_NOT_FOUND: 'ALIAS_NOT_FOUND',
  EXTERNAL_DESTINATION: 'EXTERNAL_DESTINATION',
  REACHABLE_CYCLE: 'REACHABLE_CYCLE',
  EMPTY_ENDPOINT: 'EMPTY_ENDPOINT',
  UNVERIFIED_ENDPOINT: 'UNVERIFIED_ENDPOINT',
  PRINCIPAL_SPLIT: 'PRINCIPAL_SPLIT',
  APPLICANT_MISMATCH: 'APPLICANT_MISMATCH',
  ALIAS_ASSIGNED_TO_OTHER: 'ALIAS_ASSIGNED_TO_OTHER',
  // 回包完成阶段
  CHALLENGE_NOT_FOUND: 'CHALLENGE_NOT_FOUND',
  CHALLENGE_EXPIRED: 'CHALLENGE_EXPIRED',
  CHALLENGE_INVALIDATED: 'CHALLENGE_INVALIDATED',
  CHALLENGE_ALREADY_COMPLETED: 'CHALLENGE_ALREADY_COMPLETED',
  CHALLENGE_LOCKED: 'CHALLENGE_LOCKED',
  CODE_MISMATCH: 'CODE_MISMATCH',
  BINDING_DRIFT: 'BINDING_DRIFT',
  ALIAS_REASSIGNED: 'ALIAS_REASSIGNED',
  GRAPH_INELIGIBLE_NOW: 'GRAPH_INELIGIBLE_NOW',
  // 事件流
  INVALID_EVENT: 'INVALID_EVENT',
  EVENT_VERSION_CONFLICT: 'EVENT_VERSION_CONFLICT',
});

/** 原因码的中文说明（仅用于日志/返回 message，判定一律使用 code）。 */
export const ReasonMessage = Object.freeze({
  [Reason.ALIAS_NOT_FOUND]: '待登记的别名在转发图中不存在',
  [Reason.EXTERNAL_DESTINATION]: '可达路径包含开放的外部目的地，因素必须停用',
  [Reason.REACHABLE_CYCLE]: '可达转发图中存在环路，无法确定最终终点',
  [Reason.EMPTY_ENDPOINT]: '存在转发目标为空的别名（空终点）',
  [Reason.UNVERIFIED_ENDPOINT]: '存在没有已验证主体的最终邮箱',
  [Reason.PRINCIPAL_SPLIT]: '所有有效终点不属于同一个申请主体',
  [Reason.APPLICANT_MISMATCH]: '申请主体与终点已验证主体不一致',
  [Reason.ALIAS_ASSIGNED_TO_OTHER]: '别名当前分配给另一主体，不能为该申请人发起挑战',
  [Reason.CHALLENGE_NOT_FOUND]: '挑战不存在',
  [Reason.CHALLENGE_EXPIRED]: '挑战已过期',
  [Reason.CHALLENGE_INVALIDATED]: '挑战绑定的可达子图在发起后发生相关变更，旧绑定已失效，必须重新验证',
  [Reason.CHALLENGE_ALREADY_COMPLETED]: '挑战已完成，挑战码为单次有效',
  [Reason.CHALLENGE_LOCKED]: '错误回包次数过多，挑战已锁定',
  [Reason.CODE_MISMATCH]: '挑战码不正确',
  [Reason.BINDING_DRIFT]: '当前可达子图与发起时绑定快照不一致',
  [Reason.ALIAS_REASSIGNED]: '别名已再次分配给另一主体，旧账号回包不能完成旧绑定',
  [Reason.GRAPH_INELIGIBLE_NOW]: '当前转发图不再满足发起条件',
});

/**
 * 把多种图输入形态归一化为内部状态：
 *   graph: { 'alias@x': ['a@x', 'b@y'] }
 *       或 { 'alias@x': { forwards: ['a@x'] } }
 *   也支持边表：{ edges: [{ from, to }] }
 *
 * 返回 Map<规范化地址, { forwards: string[]（已规范化，保序） }>。
 */
export function normalizeGraphInput(graph) {
  const nodes = new Map();
  if (graph === undefined || graph === null) {
    return nodes;
  }

  const addNode = (rawAddress, forwards) => {
    const address = normalizeAddress(rawAddress);
    const existing = nodes.get(address);
    const list = (forwards ?? []).map(normalizeAddress);
    if (existing) {
      existing.forwards.push(...list);
    } else {
      nodes.set(address, { forwards: list });
    }
  };

  if (Array.isArray(graph.edges)) {
    for (const edge of graph.edges) {
      if (!edge || typeof edge.from !== 'string' || typeof edge.to !== 'string') {
        throw new TypeError('graph.edges 中的边必须包含字符串 from/to');
      }
      addNode(edge.from, [edge.to]);
    }
    // 边表形态下也允许附带邻接表字段
    if (graph.nodes && typeof graph.nodes === 'object') {
      for (const [addr, node] of Object.entries(graph.nodes)) {
        addNode(addr, Array.isArray(node) ? node : node?.forwards);
      }
    }
    return nodes;
  }

  if (typeof graph !== 'object') {
    throw new TypeError('graph 必须是邻接表对象或 { edges } 边表');
  }

  for (const [rawAddress, value] of Object.entries(graph)) {
    if (Array.isArray(value)) {
      addNode(rawAddress, value);
    } else if (value && typeof value === 'object' && Array.isArray(value.forwards)) {
      addNode(rawAddress, value.forwards);
    } else {
      throw new TypeError(`图节点 ${rawAddress} 必须是目标数组或 { forwards: string[] }`);
    }
  }
  return nodes;
}

/**
 * 归一化“最终邮箱 -> 已验证主体”输入。
 * 值可以是主体 id 字符串，或 { principalId, verified? }。
 */
export function normalizeEndpointsInput(endpoints) {
  const map = new Map();
  if (!endpoints) {
    return map;
  }
  if (typeof endpoints !== 'object' || Array.isArray(endpoints)) {
    throw new TypeError('endpoints 必须是对象：邮箱地址 -> 主体');
  }
  for (const [rawAddress, value] of Object.entries(endpoints)) {
    const address = normalizeAddress(rawAddress);
    if (typeof value === 'string') {
      if (!value.trim()) {
        throw new TypeError(`终点 ${address} 的主体 id 为空`);
      }
      map.set(address, { principalId: value.trim(), verified: true });
    } else if (value && typeof value === 'object' && typeof value.principalId === 'string') {
      map.set(address, {
        principalId: value.principalId.trim(),
        verified: value.verified !== false,
      });
    } else {
      throw new TypeError(`终点 ${address} 必须映射到主体 id 或 { principalId, verified }`);
    }
  }
  return map;
}

/** 构造分析所需的只读状态视图。 */
export function createGraphState({ domains = [], graph, endpoints, assignments = new Map() } = {}) {
  const domainSet = new Set(
    (Array.isArray(domains) ? domains : [...domains])
      .map((d) => normalizeAddress(d))
      .filter(Boolean),
  );
  const nodes = graph instanceof Map ? graph : normalizeGraphInput(graph);
  const principals = endpoints instanceof Map ? endpoints : normalizeEndpointsInput(endpoints);
  const assignmentMap = assignments instanceof Map
    ? assignments
    : new Map(Object.entries(assignments ?? {}).map(([a, p]) => [normalizeAddress(a), p]));
  return { domains: domainSet, nodes, principals, assignments: assignmentMap };
}

/**
 * 从根别名出发做迭代 DFS，分析可达子图。
 *
 * 判定：
 *  - 根别名必须存在转发规则；
 *  - 转发目标若本身是图节点则继续展开（含空 forwards 的别名 => 空终点）；
 *  - 否则视为最终邮箱：域名不在受管域集合 => 外部目的地；
 *    没有 verified 主体记录 => 未验证终点；
 *    否则收集其主体；
 *  - 用三色标记 + 当前路径识别可达环路（菱形汇合不算环）。
 *
 * 返回结构同时供发起校验与绑定快照复用。
 */
export function analyzeReachability(rootRaw, state) {
  const root = normalizeAddress(rootRaw);
  const findings = [];
  const aliasSet = new Set();
  const endpointMap = new Map();
  const principalSet = new Set();
  const color = new Map(); // 1 = 在当前 DFS 路径上，2 = 已完成
  const path = [];

  const classifyTerminal = (address) => {
    const domain = domainOf(address);
    if (domain !== null && !state.domains.has(domain)) {
      findings.push({
        code: Reason.EXTERNAL_DESTINATION,
        address,
        domain,
        detail: `目的地域名 ${domain} 不在受管域集合内`,
      });
      return;
    }
    const record = state.principals.get(address);
    if (!record || record.verified !== true || !record.principalId) {
      findings.push({
        code: Reason.UNVERIFIED_ENDPOINT,
        address,
        detail: record ? '终点主体未标记为已验证' : '缺少该最终邮箱的已验证主体记录',
      });
      return;
    }
    endpointMap.set(address, record.principalId);
    principalSet.add(record.principalId);
  };

  if (!state.nodes.has(root)) {
    findings.push({
      code: Reason.ALIAS_NOT_FOUND,
      address: root,
      detail: '根别名没有转发规则',
    });
    return finalize();
  }

  color.set(root, 1);
  path.push(root);
  const stack = [{ addr: root, next: 0 }];

  while (stack.length > 0) {
    const frame = stack[stack.length - 1];
    const addr = frame.addr;
    const node = state.nodes.get(addr);

    if (frame.next === 0) {
      aliasSet.add(addr);
      if (node.forwards.length === 0) {
        findings.push({
          code: Reason.EMPTY_ENDPOINT,
          address: addr,
          detail: '别名的转发目标列表为空，路径在此中断',
        });
      }
    }

    if (frame.next < node.forwards.length) {
      const target = normalizeAddress(node.forwards[frame.next]);
      frame.next += 1;
      const targetColor = color.get(target);

      if (targetColor === 1) {
        const start = path.indexOf(target);
        const cycle = path.slice(start).concat(target);
        findings.push({
          code: Reason.REACHABLE_CYCLE,
          address: target,
          cycle,
          detail: `检测到可达环路: ${cycle.join(' -> ')}`,
        });
        continue;
      }
      if (targetColor === 2) {
        // 菱形拓扑中已完整分析过的汇合节点，不重复展开
        continue;
      }

      color.set(target, 1);
      path.push(target);
      if (state.nodes.has(target)) {
        stack.push({ addr: target, next: 0 });
      } else {
        classifyTerminal(target);
        color.set(target, 2);
        path.pop();
      }
    } else {
      color.set(addr, 2);
      path.pop();
      stack.pop();
    }
  }

  return finalize();

  function finalize() {
    const reachableAliases = [...aliasSet].sort();
    const reachableEndpoints = [...endpointMap.entries()]
      .map(([address, principalId]) => ({ address, principalId }))
      .sort((a, b) => (a.address < b.address ? -1 : a.address > b.address ? 1 : 0));
    const principalIds = [...principalSet].sort();

    if (findings.length === 0 && principalIds.length === 0) {
      findings.push({
        code: Reason.EMPTY_ENDPOINT,
        address: root,
        detail: '可达子图没有任何有效最终终点',
      });
    }

    let primaryCode = null;
    const priority = [
      Reason.ALIAS_NOT_FOUND,
      Reason.EXTERNAL_DESTINATION,
      Reason.REACHABLE_CYCLE,
      Reason.EMPTY_ENDPOINT,
      Reason.UNVERIFIED_ENDPOINT,
    ];
    for (const code of priority) {
      if (findings.some((f) => f.code === code)) {
        primaryCode = code;
        break;
      }
    }
    if (primaryCode === null && principalIds.length > 1) {
      primaryCode = Reason.PRINCIPAL_SPLIT;
    }

    const eligible = findings.length === 0 && principalIds.length === 1;
    return {
      root,
      eligible,
      primaryCode,
      findings,
      reachableAliases,
      reachableEndpoints,
      principalIds,
    };
  }
}

/**
 * 计算发起时刻的可达子图绑定快照与哈希。
 * 哈希只覆盖语义子图（受管域、可达别名的规范化转发边、可达终点主体、
 * 可达别名的当前分配、申请人主体），不覆盖版本号与时间戳，
 * 以便完成回包时用同一语义核做漂移比对；版本号单独绑定在记录上。
 */
export function computeBinding(analysis, state, { applicantPrincipal, graphVersion }) {
  const aliases = {};
  for (const alias of analysis.reachableAliases) {
    const node = state.nodes.get(alias);
    aliases[alias] = [...new Set(node.forwards.map(normalizeAddress))].sort();
  }

  const endpoints = {};
  for (const endpoint of analysis.reachableEndpoints) {
    endpoints[endpoint.address] = endpoint.principalId;
  }

  const aliasAssignments = {};
  for (const alias of analysis.reachableAliases) {
    const principal = state.assignments.get(alias);
    if (principal !== undefined && principal !== null) {
      aliasAssignments[alias] = principal;
    }
  }

  const core = {
    rootAlias: analysis.root,
    applicantPrincipal,
    managedDomains: [...state.domains].sort(),
    aliases,
    endpoints,
    aliasAssignments,
  };

  return {
    binding: { ...core, graphVersion, schema: 'alias-factor-binding/v1' },
    bindingHash: sha256Hex(canonicalJson(core)),
  };
}
