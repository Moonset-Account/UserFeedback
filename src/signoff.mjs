// src/signoff.mjs
// 可重放的表单签认模块（零依赖，仅使用 Node.js 内置能力）。
//
// 领域模型（与题面一一对应）：
//   1. 版本化表单字段 Field：每次“提交式改写”产生单调递增的新版本与值摘要；
//      草稿编辑只写入 draft 工作区，不推进权威版本；draft.undo 丢弃草稿。
//   2. 字段依赖图 DAG：dependencies[F] = F 的直接上游字段；
//      一次本人复核确认的覆盖范围 = 本人实际看过的字段 ∪ 其全部（传递）依赖，
//      并对覆盖范围内每个字段在确认时刻的 {version, digest} 做快照绑定。
//   3. 同一终端上的三类事件：
//        self.edit      本人操作（角色必须为 self）
//        agent.fill     代办人代填（角色必须为 agent）
//        review.confirm 本人复核（角色必须为 self；external=true 表示具有外部效力）
//      另有编辑生命周期事件 draft.edit / draft.undo，以及签发记录 issuance。
//   4. 签发评估：对每个目标字段，选取最近一次“直接看过该字段”的确认做复用判定；
//      版本快照完全一致即可沿用（纯草稿撤销不产生新版本，天然命中）；
//      版本漂移时，若“改写→改回”区间内存在覆盖该漂移上游、具有外部效力的确认，
//      则旧确认判定为 external-chain-taint，不可复用，并归因到具体的人/确认。
//
// 所有状态都由事件日志归约得到；snapshot()/restoreSnapshot() 可完整重放。

import { createHash } from 'node:crypto';

export const SIGN_OFF_FORMAT = 'replayable-signoff/1';
export const SIGN_OFF_SNAPSHOT_VERSION = 1;

export const EVENT_TYPES = Object.freeze([
  'self.edit',
  'agent.fill',
  'draft.edit',
  'draft.undo',
  'review.confirm',
  'issuance',
]);

const ROLE_REQUIREMENTS = Object.freeze({
  'self.edit': 'self',
  'agent.fill': 'agent',
  'review.confirm': 'self',
  issuance: 'self',
});

export const DEFAULT_POLICY = Object.freeze({
  // false（默认，防御性严格版本绑定）：只要绑定版本与当前权威版本不一致就不沿用，
  //   即使值已改回原值；外部效力确认的污染判定仍会给出专门原因与归因。
  // true：允许“值摘要已恢复且区间内无外部效力确认”的干净往返沿用
  //   （value-restored-clean-lineage）；若区间内有外部效力确认，污染否决仍生效。
  allowValueRestore: false,
});

export class SignoffError extends Error {
  constructor(code, message, details = {}) {
    super(message);
    this.name = 'SignoffError';
    this.code = code;
    this.details = details;
  }
}

// ---------------------------------------------------------------------------
// 摘要与规范化
// ---------------------------------------------------------------------------

/** 稳定的 JSON 规范化序列化：对象键排序，避免键序影响摘要。 */
export function canonicalStringify(value) {
  if (value === undefined) return 'null';
  if (value === null) return 'null';
  const t = typeof value;
  if (t === 'string') return JSON.stringify(value);
  if (t === 'number' || t === 'boolean') return JSON.stringify(value);
  if (t === 'bigint') return JSON.stringify({ __bigint__: value.toString() });
  if (t === 'function' || t === 'symbol') return 'null';
  if (value instanceof Date) return JSON.stringify({ __date__: value.toISOString() });
  if (Array.isArray(value)) return `[${value.map(canonicalStringify).join(',')}]`;
  if (t === 'object') {
    const keys = Object.keys(value).sort();
    return `{${keys.map((k) => `${JSON.stringify(k)}:${canonicalStringify(value[k])}`).join(',')}}`;
  }
  return JSON.stringify(String(value));
}

/** 计算字段值的内容摘要（sha256，带算法前缀）。 */
export function contentDigest(value) {
  return `sha256:${createHash('sha256').update(canonicalStringify(value), 'utf8').digest('hex')}`;
}

function cloneJson(value) {
  return value === undefined ? undefined : structuredClone(value);
}

// ---------------------------------------------------------------------------
// 字段定义与依赖图
// ---------------------------------------------------------------------------

export function normalizeFieldDefs(fields) {
  if (Array.isArray(fields)) {
    return fields.map((f) => {
      if (!f || typeof f !== 'object' || typeof f.id !== 'string' || f.id.length === 0) {
        throw new SignoffError('INVALID_FIELD_DEF', '字段定义必须包含非空字符串 id', { fields });
      }
      return { ...f };
    });
  }
  if (fields && typeof fields === 'object') {
    return Object.entries(fields).map(([id, def]) => {
      if (def && typeof def === 'object') return { id, ...def };
      return { id, value: def };
    });
  }
  throw new SignoffError('INVALID_FIELD_DEF', 'fields 必须是数组或 id->定义 的对象');
}

/** 校验依赖引用并检测环；返回 Map<fieldId, directUpstreamIds[]>。 */
export function buildDependencyGraph(dependencies, fieldIds) {
  const ids = [...new Set(fieldIds)];
  const idSet = new Set(ids);
  const graph = new Map(ids.map((id) => [id, []]));

  const src = dependencies ?? {};
  if (Array.isArray(src)) {
    throw new SignoffError('INVALID_DEPENDENCIES', 'dependencies 必须是 {字段id: 上游id[]} 对象');
  }
  for (const [id, upstream] of Object.entries(src)) {
    if (!idSet.has(id)) {
      throw new SignoffError('UNKNOWN_FIELD', `依赖关系引用了未定义字段 "${id}"`, { fieldId: id });
    }
    if (!Array.isArray(upstream)) {
      throw new SignoffError('INVALID_DEPENDENCIES', `字段 "${id}" 的依赖必须是数组`, { fieldId: id });
    }
    const list = [...new Set(upstream.map((u) => String(u)))];
    for (const u of list) {
      if (!idSet.has(u)) {
        throw new SignoffError('UNKNOWN_FIELD', `字段 "${id}" 依赖了未定义字段 "${u}"`, {
          fieldId: id,
          dependency: u,
        });
      }
    }
    graph.set(id, list);
  }

  // DFS 环检测：state 2 = 在当前栈中
  const visitState = new Map(); // 0 未访问 / 2 访问中 / 1 完成
  const stack = [];
  const visit = (node) => {
    const s = visitState.get(node) ?? 0;
    if (s === 1) return;
    if (s === 2) {
      const cycle = [...stack.slice(stack.indexOf(node)), node];
      throw new SignoffError('DEPENDENCY_CYCLE', `字段依赖图存在环：${cycle.join(' -> ')}`, { cycle });
    }
    visitState.set(node, 2);
    stack.push(node);
    for (const upstream of graph.get(node) ?? []) visit(upstream);
    stack.pop();
    visitState.set(node, 1);
  };
  for (const id of ids) visit(id);

  return graph;
}

/** 返回 fieldId 的全部传递上游（不含自身），按 DFS 首次发现顺序。 */
export function dependencyClosure(graph, fieldId) {
  const out = [];
  const seen = new Set();
  const walk = (node) => {
    for (const upstream of graph.get(node) ?? []) {
      if (!seen.has(upstream)) {
        seen.add(upstream);
        out.push(upstream);
        walk(upstream);
      }
    }
  };
  walk(fieldId);
  return out;
}

function normalizePolicy(policy) {
  return { ...DEFAULT_POLICY, ...(policy ?? {}) };
}

function normalizeActor(actor) {
  if (!actor || typeof actor !== 'object') {
    throw new SignoffError('INVALID_ACTOR', '事件必须携带当前操作人 actor={id,name,role}');
  }
  const { id, name, role } = actor;
  if (id === undefined || id === null || String(id).length === 0) {
    throw new SignoffError('INVALID_ACTOR', '操作人缺少 id');
  }
  if (name === undefined || name === null || String(name).length === 0) {
    throw new SignoffError('INVALID_ACTOR', '操作人缺少 name');
  }
  if (!['self', 'agent', 'system'].includes(role)) {
    throw new SignoffError('INVALID_ACTOR_ROLE', `操作人角色必须是 self/agent/system，收到 "${role}"`, { role });
  }
  return { id: String(id), name: String(name), role };
}

// ---------------------------------------------------------------------------
// 初始状态
// ---------------------------------------------------------------------------

function createInitialState({ fields, dependencies, policy }) {
  const fieldDefs = normalizeFieldDefs(fields);
  const ids = fieldDefs.map((f) => f.id);
  const graph = buildDependencyGraph(dependencies, ids);

  const fieldStates = new Map();
  for (const def of fieldDefs) {
    const initialVersion = Number.isInteger(def.version) && def.version > 0 ? def.version : 1;
    const value = def.value === undefined ? null : def.value;
    const digest = contentDigest(value);
    fieldStates.set(def.id, {
      id: def.id,
      label: typeof def.label === 'string' && def.label ? def.label : def.id,
      // 当前权威版本（草稿不计入版本）
      version: initialVersion,
      value,
      digest,
      // 版本修订历史；seq=0 的 bootstrap 是字段初始版本
      history: [
        {
          seq: 0,
          eventId: 'bootstrap',
          kind: 'bootstrap',
          version: initialVersion,
          value: cloneJson(value),
          digest,
          at: def.at ?? null,
          actor: null,
        },
      ],
      // 未提交草稿工作区；null 表示无草稿
      draft: null,
    });
  }

  return {
    format: SIGN_OFF_FORMAT,
    seq: 0,
    fieldDefs: cloneJson(fieldDefs),
    graph,
    fields: fieldStates,
    events: [],
    confirmations: new Map(),
    confirmationOrder: [],
    issuanceRecords: [],
    policy: normalizePolicy(policy),
  };
}

function requireField(state, fieldId) {
  const f = state.fields.get(fieldId);
  if (!f) {
    throw new SignoffError('UNKNOWN_FIELD', `未知字段 "${fieldId}"`, { fieldId });
  }
  return f;
}

// ---------------------------------------------------------------------------
// 事件归约（纯状态转移；不做 IO、不读时钟）
// ---------------------------------------------------------------------------

function applyEvent(state, event) {
  const requiredRole = ROLE_REQUIREMENTS[event.type];
  if (requiredRole) {
    if (!event.actor || event.actor.role !== requiredRole) {
      throw new SignoffError(
        'FORBIDDEN_ROLE',
        `事件 ${event.type} 要求操作人角色为 "${requiredRole}"，实际为 "${event.actor?.role ?? '缺失'}"`,
        { type: event.type, expected: requiredRole, actual: event.actor?.role ?? null },
      );
    }
  } else if (event.type === 'draft.edit' || event.type === 'draft.undo') {
    if (!event.actor || !['self', 'agent'].includes(event.actor.role)) {
      throw new SignoffError('FORBIDDEN_ROLE', `事件 ${event.type} 仅允许本人或代办人操作`, {
        type: event.type,
        actual: event.actor?.role ?? null,
      });
    }
  }

  const p = event.payload ?? {};

  switch (event.type) {
    case 'self.edit':
    case 'agent.fill': {
      const field = requireField(state, p.fieldId);
      const value = p.value === undefined ? null : p.value;
      const version = field.version + 1;
      const digest = contentDigest(value);
      field.version = version;
      field.value = cloneJson(value);
      field.digest = digest;
      field.history.push({
        seq: event.seq,
        eventId: event.id,
        kind: event.type === 'agent.fill' ? 'agent-fill' : 'self-edit',
        version,
        value: cloneJson(value),
        digest,
        at: event.at,
        actor: cloneJson(event.actor),
      });
      // 提交式改写使任何未决草稿失效
      field.draft = null;
      break;
    }

    case 'draft.edit': {
      const field = requireField(state, p.fieldId);
      const value = p.value === undefined ? null : p.value;
      field.draft = {
        value: cloneJson(value),
        digest: contentDigest(value),
        baseVersion: field.version,
        baseDigest: field.digest,
        seq: event.seq,
        eventId: event.id,
        at: event.at,
        actor: cloneJson(event.actor),
      };
      break;
    }

    case 'draft.undo': {
      const field = requireField(state, p.fieldId);
      if (field.draft) {
        field.draft = null;
      }
      break;
    }

    case 'review.confirm': {
      const viewed = p.viewed;
      if (!Array.isArray(viewed) || viewed.length === 0) {
        throw new SignoffError('EMPTY_VIEWED', '本人复核事件必须包含至少一个实际看过的字段');
      }
      const seenViewed = new Set();
      const viewedItems = [];
      for (const item of viewed) {
        if (!item || typeof item !== 'object' || typeof item.fieldId !== 'string') {
          throw new SignoffError('INVALID_VIEWED_ITEM', 'viewed 条目必须是 {fieldId, summary}');
        }
        requireField(state, item.fieldId);
        if (seenViewed.has(item.fieldId)) {
          throw new SignoffError('DUPLICATE_VIEWED_FIELD', `复核事件中字段 "${item.fieldId}" 重复出现`, {
            fieldId: item.fieldId,
          });
        }
        seenViewed.add(item.fieldId);
        viewedItems.push({
          fieldId: item.fieldId,
          summary: item.summary ?? null,
          claimedDigest: typeof item.digest === 'string' ? item.digest : null,
        });
      }

      // 覆盖集合 = 看过的字段 + 全部传递依赖
      const coverageSet = new Set(viewedItems.map((v) => v.fieldId));
      for (const v of viewedItems) {
        for (const dep of dependencyClosure(state.graph, v.fieldId)) coverageSet.add(dep);
      }
      // 按字段定义顺序排列，保证快照可重放且稳定
      const coverageFieldIds = state.fieldDefs.map((d) => d.id).filter((id) => coverageSet.has(id));

      const bindings = {};
      const viewChecks = [];
      const draftAtReview = [];
      for (const id of coverageFieldIds) {
        const f = state.fields.get(id);
        bindings[id] = { version: f.version, digest: f.digest };
      }
      for (const v of viewedItems) {
        const f = state.fields.get(v.fieldId);
        let digestMatches = null;
        if (v.claimedDigest) digestMatches = v.claimedDigest === f.digest;
        viewChecks.push({
          fieldId: v.fieldId,
          summary: v.summary,
          claimedDigest: v.claimedDigest,
          actualDigest: f.digest,
          digestMatches,
        });
        if (f.draft) {
          draftAtReview.push({ fieldId: v.fieldId, draftDigest: f.draft.digest, baseVersion: f.draft.baseVersion });
        }
      }

      const confirmationId =
        typeof p.confirmationId === 'string' && p.confirmationId.length > 0 ? p.confirmationId : `C${event.seq}`;
      if (state.confirmations.has(confirmationId)) {
        throw new SignoffError('DUPLICATE_CONFIRMATION', `确认编号 "${confirmationId}" 已存在`, {
          confirmationId,
        });
      }

      const confirmation = {
        id: confirmationId,
        eventId: event.id,
        eventSeq: event.seq,
        at: event.at,
        confirmer: cloneJson(event.actor),
        external: p.external === true,
        externalRef: typeof p.externalRef === 'string' ? p.externalRef : null,
        viewed: viewChecks.map((c) => ({
          fieldId: c.fieldId,
          summary: c.summary,
          claimedDigest: c.claimedDigest,
        })),
        viewedFieldIds: viewedItems.map((v) => v.fieldId),
        coverageFieldIds,
        bindings,
        viewChecks,
        draftAtReview,
      };
      state.confirmations.set(confirmationId, confirmation);
      state.confirmationOrder.push(confirmationId);
      // 回写编号，使事件日志自描述
      event.payload = { ...p, confirmationId };
      break;
    }

    case 'issuance': {
      state.issuanceRecords.push({
        seq: event.seq,
        eventId: event.id,
        at: event.at,
        actor: cloneJson(event.actor),
        scope: cloneJson(p.scope ?? []),
        decision: cloneJson(p.decision ?? null),
      });
      break;
    }

    default:
      throw new SignoffError('UNKNOWN_EVENT_TYPE', `未知事件类型 "${event.type}"`, { type: event.type });
  }

  state.seq = Math.max(state.seq, event.seq);
}

// ---------------------------------------------------------------------------
// 复用判定与签发评估
// ---------------------------------------------------------------------------

function findBoundRevision(field, bound) {
  // 既接受版本号，也接受绑定快照 { version, digest }
  const version = typeof bound === 'number' ? bound : bound?.version;
  return field.history.find((h) => h.version === version) ?? field.history[0];
}

/**
 * 定位“改写上游再改回原值”的区间。
 * 返回 { departSeq, restoreSeq }：depart = 绑定版本之后的第一次改写事件，
 * restore = 其后第一个值摘要回到绑定摘要的修订；若当前未改回则 restoreSeq=null。
 */
function findRoundTripInterval(field, bound) {
  const boundRev = findBoundRevision(field, bound.version);
  const afterBound = field.history.filter((h) => h.seq > boundRev.seq);
  const depart = afterBound[0] ?? null;
  if (!depart) return { departSeq: null, restoreSeq: null, departVersion: null, restoreVersion: null };
  const restore = afterBound.find((h) => h.seq > depart.seq && h.digest === bound.digest) ?? null;
  return {
    departSeq: depart.seq,
    restoreSeq: restore ? restore.seq : null,
    departVersion: depart.version,
    restoreVersion: restore ? restore.version : null,
  };
}

/** 查找区间内具有外部效力、且覆盖该漂移字段的确认（题面归因核心）。 */
function findTaintingConfirmations(state, fieldId, afterSeq, interval) {
  const found = [];
  for (const c of state.confirmations.values()) {
    if (!c.external) continue;
    if (c.eventSeq <= afterSeq) continue;
    if (!c.coverageFieldIds.includes(fieldId)) continue;
    if (interval.departSeq != null && interval.restoreSeq != null) {
      // “其间”= 改写事件之后、改回事件之前
      if (!(c.eventSeq > interval.departSeq && c.eventSeq < interval.restoreSeq)) continue;
    } else if (interval.restoreSeq === null && interval.departSeq != null) {
      // 尚未改回：外部确认见证了漂移状态本身，仍属链路上的外部效力节点
      if (c.eventSeq > interval.departSeq) {
        // keep
      } else continue;
    }
    found.push({
      kind: 'external-confirmation',
      confirmationId: c.id,
      eventId: c.eventId,
      eventSeq: c.eventSeq,
      at: c.at,
      person: { ...c.confirmer },
      external: true,
      externalRef: c.externalRef,
      coveredFieldIds: [...c.coverageFieldIds],
      viewedFieldIds: [...c.viewedFieldIds],
    });
  }
  return found.sort((a, b) => a.eventSeq - b.eventSeq);
}

function publicNodeCheck(n) {
  return {
    fieldId: n.fieldId,
    boundVersion: n.boundVersion,
    currentVersion: n.currentVersion,
    versionMatch: n.versionMatch,
    boundDigest: n.boundDigest,
    currentDigest: n.currentDigest,
    digestMatch: n.digestMatch,
    restoredToBoundValue: n.restored,
  };
}

/**
 * 判定单个确认对某个目标字段当前状态是否可复用。
 * 返回结构化判定（纯数据，可直接序列化/断言）。
 */
export function judgeConfirmation(confirmation, targetFieldId, state, policy = DEFAULT_POLICY) {
  const pol = normalizePolicy(policy);
  const nodeChecks = confirmation.coverageFieldIds.map((id) => {
    const f = state.fields.get(id);
    const bound = confirmation.bindings[id];
    const versionMatch = f.version === bound.version;
    const digestMatch = f.digest === bound.digest;
    return {
      fieldId: id,
      boundVersion: bound.version,
      currentVersion: f.version,
      boundDigest: bound.digest,
      currentDigest: f.digest,
      versionMatch,
      digestMatch,
      restored: !versionMatch && digestMatch,
    };
  });

  // 输入的“实际看过摘要”与确认时刻的字段内容摘要不符：该确认的看过证据不自洽
  const integrityBad = confirmation.viewChecks.find((v) => v.digestMatches === false);
  if (integrityBad) {
    return {
      confirmationId: confirmation.id,
      targetFieldId,
      reusable: false,
      basis: null,
      reason: 'view-summary-mismatch',
      message: `确认 ${confirmation.id} 对字段 "${integrityBad.fieldId}" 的看过摘要与当时版本内容摘要不一致`,
      nodeChecks: nodeChecks.map(publicNodeCheck),
      causes: [],
    };
  }

  const drifted = nodeChecks.filter((n) => !n.versionMatch);
  if (drifted.length === 0) {
    return {
      confirmationId: confirmation.id,
      targetFieldId,
      reusable: true,
      basis: 'exact-version',
      reason: null,
      message: `确认 ${confirmation.id} 的全部绑定版本（含依赖值）与当前权威版本一致，可沿用`,
      nodeChecks: nodeChecks.map(publicNodeCheck),
      causes: [],
    };
  }

  // 版本已漂移：逐节点检查“改写-改回”区间中的外部效力确认
  const causes = [];
  const driftTriggers = [];
  for (const n of drifted) {
    const field = state.fields.get(n.fieldId);
    const interval = findRoundTripInterval(field, confirmation.bindings[n.fieldId]);
    const taints = findTaintingConfirmations(state, n.fieldId, confirmation.eventSeq, interval);
    for (const t of taints) causes.push({ ...t, viaFieldId: n.fieldId });

    const boundRev = findBoundRevision(field, confirmation.bindings[n.fieldId]);
    const departRev = field.history.find((h) => h.seq > boundRev.seq) ?? null;
    if (departRev) {
      driftTriggers.push({
        fieldId: n.fieldId,
        eventId: departRev.eventId,
        seq: departRev.seq,
        at: departRev.at,
        actor: departRev.actor ? { ...departRev.actor } : null,
        fromVersion: boundRev.version,
        toVersion: departRev.version,
        valueChanged: departRev.digest !== boundRev.digest,
        roundTripInterval: interval,
      });
    }
  }

  // 归因去重（同一外部确认可能经多个依赖节点命中）
  const dedupCauses = [];
  const causeKeys = new Set();
  for (const c of causes) {
    const key = c.confirmationId;
    if (causeKeys.has(key)) continue;
    causeKeys.add(key);
    dedupCauses.push(c);
  }

  if (dedupCauses.length > 0) {
    const who = dedupCauses.map((c) => `${c.person.name}(${c.person.id}) 的确认 ${c.confirmationId}`).join('；');
    return {
      confirmationId: confirmation.id,
      targetFieldId,
      reusable: false,
      basis: null,
      reason: 'intervening-external-confirmation',
      message:
        `确认 ${confirmation.id} 绑定的上游字段在改写后改回原值，但其间存在具有外部效力的确认：${who}；` +
        '版本血缘已被外部签认穿过，旧确认不可复用，相关字段必须重新展示本人复核',
      nodeChecks: nodeChecks.map(publicNodeCheck),
      causes: dedupCauses,
      driftTriggers,
    };
  }

  const allRestored = drifted.every((n) => n.digestMatch);
  if (allRestored && pol.allowValueRestore) {
    return {
      confirmationId: confirmation.id,
      targetFieldId,
      reusable: true,
      basis: 'value-restored-clean-lineage',
      reason: null,
      message: `确认 ${confirmation.id} 绑定的字段值均已恢复为确认时内容，且区间内无外部效力确认，按策略允许沿用`,
      nodeChecks: nodeChecks.map(publicNodeCheck),
      causes: [],
      driftTriggers,
    };
  }

  const contentChanged = drifted.some((n) => !n.digestMatch);
  const reason = contentChanged ? 'dependency-content-changed' : 'version-drift';
  return {
    confirmationId: confirmation.id,
    targetFieldId,
    reusable: false,
    basis: null,
    reason,
    message:
      reason === 'dependency-content-changed'
        ? `确认 ${confirmation.id} 覆盖的字段或其依赖值已发生实质变化，旧确认不再覆盖当前内容`
        : `确认 ${confirmation.id} 绑定的字段版本已推进（当前为新版本，即便值相同），按严格版本绑定策略不可沿用`,
    nodeChecks: nodeChecks.map(publicNodeCheck),
    causes: [],
    driftTriggers,
  };
}

function judgmentToPublic(j) {
  return {
    confirmationId: j.confirmationId,
    reusable: j.reusable,
    basis: j.basis,
    reason: j.reason,
    message: j.message,
    causes: cloneJson(j.causes ?? []),
    driftTriggers: cloneJson(j.driftTriggers ?? []),
    nodeChecks: cloneJson(j.nodeChecks ?? []),
  };
}

/**
 * 签发评估（纯函数）：计算仍需本人复核的最小字段集合与逐项归因。
 * options.fields 限定签发范围；默认评估全部字段定义。
 */
export function computeIssuance(state, options = {}) {
  const policy = normalizePolicy(options.policy ?? state.policy);
  const allIds = state.fieldDefs.map((d) => d.id);
  const scope = options.fields && options.fields.length > 0 ? [...new Set(options.fields)] : [...allIds];
  for (const id of scope) requireField(state, id);

  const required = [];
  const reused = [];
  const covered = [];
  const warnings = [];

  // 草稿告警范围 = 签发字段本身 + 它们的全部上游依赖（依赖上的未决草稿也可能影响展示）
  const draftScanIds = new Set(scope);
  for (const id of scope) {
    for (const dep of dependencyClosure(state.graph, id)) draftScanIds.add(dep);
  }
  for (const id of draftScanIds) {
    const f = state.fields.get(id);
    if (f?.draft) {
      warnings.push({
        code: 'ACTIVE_DRAFT',
        fieldId: id,
        message: `字段 "${f.label}" 存在未撤销草稿（draft@${f.draft.seq}）；签发评估基于权威版本，草稿内容不被任何确认覆盖`,
        draftEventId: f.draft.eventId,
      });
    }
  }

  for (const fieldId of scope) {
    const field = state.fields.get(fieldId);

    // 直接看过该字段的确认（确认只对“看过的字段”直接背书；依赖仅快照随附）
    const candidateIds = state.confirmationOrder.filter((cid) =>
      state.confirmations.get(cid).viewedFieldIds.includes(fieldId),
    );
    const candidates = candidateIds
      .map((cid) => state.confirmations.get(cid))
      .sort((a, b) => a.eventSeq - b.eventSeq);

    const judgments = candidates.map((c) => judgeConfirmation(c, fieldId, state, policy));
    // 从最近的确认向前找第一个可复用的
    let chosen = null;
    for (let i = judgments.length - 1; i >= 0; i -= 1) {
      if (judgments[i].reusable) {
        chosen = { confirmation: candidates[i], judgment: judgments[i] };
        break;
      }
    }

    if (chosen) {
      const { confirmation, judgment } = chosen;
      const entry = {
        fieldId,
        label: field.label,
        status: 'covered',
        reusedConfirmationId: confirmation.id,
        reusedEventSeq: confirmation.eventSeq,
        confirmer: { ...confirmation.confirmer },
        basis: judgment.basis,
        judgment: judgmentToPublic(judgment),
        allCandidates: judgments.map(judgmentToPublic),
      };
      covered.push({ fieldId, confirmationId: confirmation.id, basis: judgment.basis });
      reused.push(entry);
    } else {
      const causes = [];
      const triggerIndex = new Map();
      for (const j of judgments) {
        for (const c of j.causes ?? []) {
          if (!causes.includes(c)) causes.push(c);
        }
        for (const t of j.driftTriggers ?? []) {
          triggerIndex.set(`${t.fieldId}:${t.seq}`, t);
        }
      }
      const newest = judgments.length > 0 ? judgments[judgments.length - 1] : null;
      required.push({
        fieldId,
        label: field.label,
        status: 'needs-self-review',
        reasonCodes: [...new Set(judgments.map((j) => j.reason).filter(Boolean))],
        reasons: judgments.map((j) => ({
          confirmationId: j.confirmationId,
          reason: j.reason,
          message: j.message,
          causes: cloneJson(j.causes ?? []),
          driftTriggers: cloneJson(j.driftTriggers ?? []),
          nodeChecks: cloneJson(j.nodeChecks ?? []),
        })),
        // 扁平化的归因入口：rootCause 即题面要求的“哪个人、哪次确认”
        causes: cloneJson(causes),
        driftTriggers: cloneJson([...triggerIndex.values()]),
        rootCause: causes[0] ? cloneJson(causes[0]) : null,
        candidateConfirmations: candidates.map((c) => ({
          confirmationId: c.id,
          eventSeq: c.eventSeq,
          eventId: c.eventId,
          at: c.at,
          confirmer: { ...c.confirmer },
          external: c.external,
          externalRef: c.externalRef,
          viewedFieldIds: [...c.viewedFieldIds],
        })),
        noConfirmation: candidates.length === 0,
        primaryJudgment: newest ? judgmentToPublic(newest) : null,
      });
    }
  }

  return {
    format: 'issuance-decision/1',
    seq: state.seq,
    at: options.at ?? null,
    policy: { ...policy },
    scope,
    // 题面要求的“最小字段集合”：所有没有可复用直接确认的签发范围内字段
    minimalRereviewFields: required.map((r) => r.fieldId),
    required,
    covered,
    reused,
    warnings,
    summary: {
      scopeCount: scope.length,
      requiredCount: required.length,
      coveredCount: covered.length,
      warningCount: warnings.length,
    },
  };
}

// ---------------------------------------------------------------------------
// 引擎（有状态门面 + 事件日志 + 重放/快照）
// ---------------------------------------------------------------------------

export class SignoffEngine {
  constructor(options = {}) {
    this.clock = typeof options.clock === 'function' ? options.clock : () => new Date().toISOString();
    this.state = createInitialState(options);
    this.defaultActor = options.operator ? normalizeActor(options.operator) : null;
  }

  // -- 事件摄入 -------------------------------------------------------------

  /** 摄入一条已构造事件（主要供重放与高级用法）；返回归一化后的事件。 */
  ingest(rawEvent) {
    const event = this._normalizeEvent(rawEvent);
    applyEvent(this.state, event);
    this.state.events.push(event);
    return event;
  }

  _normalizeEvent(raw) {
    if (!raw || typeof raw !== 'object') {
      throw new SignoffError('INVALID_EVENT', '事件必须是对象');
    }
    if (!EVENT_TYPES.includes(raw.type)) {
      throw new SignoffError('UNKNOWN_EVENT_TYPE', `未知事件类型 "${raw.type}"`, { type: raw.type });
    }
    const seq = Number.isInteger(raw.seq) && raw.seq > 0 ? raw.seq : this.state.seq + 1;
    if (this.state.events.some((e) => e.seq === seq)) {
      throw new SignoffError('DUPLICATE_SEQ', `事件序号 ${seq} 重复`, { seq });
    }
    if (seq <= this.state.seq) {
      throw new SignoffError('EVENT_ORDER', `事件序号 ${seq} 小于当前日志序号 ${this.state.seq}（日志只能顺序追加）`, { seq });
    }
    const id = typeof raw.id === 'string' && raw.id ? raw.id : `E${seq}`;
    if (this.state.events.some((e) => e.id === id)) {
      throw new SignoffError('DUPLICATE_EVENT_ID', `事件 id "${id}" 重复`, { id });
    }
    const event = {
      seq,
      id,
      type: raw.type,
      at: typeof raw.at === 'string' && raw.at ? raw.at : this.clock(),
    };
    if (raw.actor !== undefined) event.actor = normalizeActor(raw.actor);
    if (raw.payload !== undefined) event.payload = cloneJson(raw.payload);
    return event;
  }

  _command(type, { actor, fieldId, value, viewed, external, externalRef, confirmationId, scope, decision, at, id, extra }) {
    if (actor === undefined && this.defaultActor) actor = this.defaultActor;
    const event = this.ingest({
      type,
      id,
      at,
      actor: actor ? normalizeActor(actor) : undefined,
      payload: { fieldId, value, viewed, external, externalRef, confirmationId, scope, decision, ...(extra ?? {}) },
    });
    return event;
  }

  /** 本人操作：本人直接改写字段（产生新版本）。 */
  applySelfEdit({ actor, fieldId, value, at, id } = {}) {
    return this._command('self.edit', { actor, fieldId, value, at, id });
  }

  /** 代办人代填：代办人改写字段（产生新版本）。 */
  applyAgentFill({ actor, fieldId, value, at, id } = {}) {
    return this._command('agent.fill', { actor, fieldId, value, at, id });
  }

  /** 草稿编辑：只写草稿工作区，不推进字段权威版本。 */
  recordDraftEdit({ actor, fieldId, value, at, id } = {}) {
    return this._command('draft.edit', { actor, fieldId, value, at, id });
  }

  /** 纯草稿撤销：丢弃当前草稿，权威版本与确认快照保持一致，旧确认可沿用。 */
  undoDraft({ actor, fieldId, at, id } = {}) {
    return this._command('draft.undo', { actor, fieldId, at, id });
  }

  /**
   * 本人复核（签认）。
   * @param {object} args
   * @param {Actor} args.actor 必须 role='self'
   * @param {Array<{fieldId:string, summary:string, digest?:string}>} args.viewed 本人实际看过的内容摘要
   * @param {boolean} [args.external] 该确认是否具有外部效力（如已提交外部受理并取得回执）
   * @param {string} [args.externalRef] 外部效力凭证号
   * @param {string} [args.confirmationId] 自定义确认编号
   */
  recordReview({ actor, viewed, external = false, externalRef = null, confirmationId, at, id } = {}) {
    const event = this._command('review.confirm', {
      actor,
      viewed,
      external,
      externalRef,
      confirmationId,
      at,
      id,
    });
    return { event, confirmation: this.getConfirmation(event.payload.confirmationId) };
  }

  /** 兼容性别名。 */
  confirmReview(args) {
    return this.recordReview(args);
  }

  /**
   * 签发：计算最小复核集合与归因，并把本次签发决策作为 issuance 事件追加进日志
   * （因此签发结果本身也可重放）。
   */
  issue({ actor, fields, at, id } = {}) {
    if (actor === undefined && this.defaultActor) actor = this.defaultActor;
    const issuedAt = typeof at === 'string' && at ? at : this.clock();
    const decision = computeIssuance(this.state, { fields, at: issuedAt });
    const event = this.ingest({
      type: 'issuance',
      id,
      at: issuedAt,
      actor: actor ? normalizeActor(actor) : undefined,
      payload: { scope: decision.scope, decision: cloneJson(decision) },
    });
    decision.issuanceEventId = event.id;
    decision.issuanceSeq = event.seq;
    return decision;
  }

  /** 只评估、不追加签发事件。 */
  evaluate(options = {}) {
    return computeIssuance(this.state, options);
  }

  /** 解释单个字段为何需要/不需要复核：列出全部候选确认与逐项判定。 */
  explainField(fieldId, options = {}) {
    requireField(this.state, fieldId);
    const decision = computeIssuance(this.state, { ...options, fields: [fieldId] });
    const entry =
      decision.required[0] ??
      decision.reused[0] ??
      null;
    const candidates = this.state.confirmationOrder
      .map((cid) => this.state.confirmations.get(cid))
      .filter((c) => c.viewedFieldIds.includes(fieldId))
      .map((c) => ({
        confirmation: this.getConfirmation(c.id),
        judgment: judgmentToPublic(judgeConfirmation(c, fieldId, this.state, options.policy ?? this.state.policy)),
      }))
      .sort((a, b) => a.confirmation.eventSeq - b.confirmation.eventSeq);
    return { field: this.getField(fieldId), entry, candidates, decision: { scope: decision.scope, warnings: decision.warnings } };
  }

  // -- 查询 -----------------------------------------------------------------

  getField(fieldId) {
    const f = requireField(this.state, fieldId);
    return {
      id: f.id,
      label: f.label,
      version: f.version,
      value: cloneJson(f.value),
      digest: f.digest,
      draft: f.draft ? cloneJson(f.draft) : null,
      history: f.history.map((h) => ({ ...h, value: cloneJson(h.value), actor: h.actor ? cloneJson(h.actor) : null })),
    };
  }

  getConfirmation(confirmationId) {
    const c = this.state.confirmations.get(confirmationId);
    if (!c) throw new SignoffError('UNKNOWN_CONFIRMATION', `未知确认 "${confirmationId}"`, { confirmationId });
    return cloneJson(c);
  }

  listConfirmations() {
    return this.state.confirmationOrder.map((id) => cloneJson(this.state.confirmations.get(id)));
  }

  getEvents() {
    return this.state.events.map((e) => cloneJson(e));
  }

  getIssuanceRecords() {
    return this.state.issuanceRecords.map((r) => cloneJson(r));
  }

  /** 当前日志序号（最后一条事件的 seq；初始为 0）。 */
  get sequence() {
    return this.state.seq;
  }

  // -- 序列化与重放 ---------------------------------------------------------

  /** 导出完整可重放快照（纯 JSON）。 */
  snapshot() {
    return {
      format: SIGN_OFF_FORMAT,
      snapshotVersion: SIGN_OFF_SNAPSHOT_VERSION,
      exportedAt: this.clock(),
      fieldDefs: cloneJson(this.state.fieldDefs),
      dependencies: Object.fromEntries([...this.state.graph.entries()].map(([id, ups]) => [id, [...ups]])),
      policy: { ...this.state.policy },
      events: this.getEvents(),
    };
  }
}

/** 便捷工厂。 */
export function createSignoffEngine(options = {}) {
  return new SignoffEngine(options);
}

/** 从事件日志重放得到引擎（events 中可含/不含 seq，按数组顺序归约）。 */
export function replaySignoff(events, options = {}) {
  if (!Array.isArray(events)) {
    throw new SignoffError('INVALID_EVENT_LOG', 'replaySignoff 的 events 必须是数组');
  }
  const engine = new SignoffEngine(options);
  for (const raw of events) engine.ingest(raw);
  return engine;
}

/** 从 snapshot() 产物完整恢复（内部即按事件日志重放）。 */
export function restoreSnapshot(snapshot) {
  if (!snapshot || snapshot.format !== SIGN_OFF_FORMAT) {
    throw new SignoffError('INVALID_SNAPSHOT', `快照 format 必须是 "${SIGN_OFF_FORMAT}"`, {
      format: snapshot?.format ?? null,
    });
  }
  return replaySignoff(snapshot.events ?? [], {
    fields: snapshot.fieldDefs,
    dependencies: snapshot.dependencies,
    policy: snapshot.policy,
    clock: () => snapshot.exportedAt ?? new Date().toISOString(),
  });
}

/**
 * 一步到位：重放事件并执行签发评估。
 * options 中 fields/fieldDefs/dependencies/policy 用于重建引擎（字段定义与依赖）；
 * 评估范围用 scope（字段 id 数组）或 at/policy 透传给 evaluate。
 */
export function evaluateEventLog(events, options = {}) {
  const { fields, fieldDefs, dependencies, policy, scope, at, ...evalOptions } = options;
  const engine = replaySignoff(events, { fields: fieldDefs ?? fields, dependencies, policy });
  const evalArgs = { ...evalOptions };
  if (scope !== undefined) evalArgs.fields = scope;
  if (at !== undefined) evalArgs.at = at;
  return engine.evaluate(evalArgs);
}

export default SignoffEngine;
