/**
 * src/model.js
 * 飞书题面场景的纯逻辑层：合成候选业务池、确定性回放脚本、
 * 队首轮换（move-to-front）与输入选区状态。
 *
 * 本文件不依赖任何 DOM / 浏览器 API，可同时被 Node 单元测试与浏览器页面引用。
 * 所有数据均为本地合成数据，不包含任何真实用户信息或外部请求。
 */

/** 题面一次 32 轮回放对应的候选规模：32 个业务编号行节点。 */
export const POOL_SIZE = 32;

/** 题面要求覆盖的两段连续回放长度。 */
export const REPLAY_ROUNDS_SHORT = 32;
export const REPLAY_ROUNDS_LONG = 45;

/** 固定随机种子，保证回放脚本可复现（“不编造测试”：脚本是确定性的、可重放的）。 */
export const DEFAULT_SEED = 20261209;

const BIZ_PREFIX = 'BIZ-';

/** 32 个互不相同的合成候选词（仅用于界面展示，业务身份由业务编号承载）。 */
const CANDIDATE_WORDS = [
  '学习', '工作', '时间', '问题', '方法', '系统', '数据', '服务',
  '用户', '产品', '设计', '开发', '测试', '性能', '网络', '安全',
  '文档', '需求', '代码', '接口', '模型', '输入', '候选', '组合',
  '焦点', '节点', '顺序', '回放', '验证', '边界', '队列', '渲染',
];

/** 由 1 基业务序号生成稳定业务编号，例如 1 -> "BIZ-0001"。 */
export function businessId(bizNo) {
  return `${BIZ_PREFIX}${String(bizNo).padStart(4, '0')}`;
}

/** 生成合成候选池；每个候选的身份主键是业务编号，而不是列表中的位置。 */
export function createCandidatePool(size = POOL_SIZE) {
  return Array.from({ length: size }, (_, i) => {
    const bizNo = i + 1;
    return {
      id: businessId(bizNo),
      bizNo,
      label: CANDIDATE_WORDS[(bizNo - 1) % CANDIDATE_WORDS.length],
      reading: `synthetic-${String(bizNo).padStart(4, '0')}`,
    };
  });
}

/** 首次建立列表时的初始顺序：按业务编号升序。 */
export function initialOrder(pool) {
  return pool.map((candidate) => candidate.id);
}

/**
 * 把指定业务编号的候选移动到队首（move-to-front），返回新数组。
 * 不修改入参；未知编号直接抛错，避免静默产生身份错乱。
 */
export function moveToFront(order, id) {
  const index = order.indexOf(id);
  if (index === -1) {
    throw new Error(`moveToFront: 未知业务编号 ${id}`);
  }
  const next = order.slice();
  next.splice(index, 1);
  next.unshift(id);
  return next;
}

/** 确定性伪随机数生成器（mulberry32）。 */
export function mulberry32(seed) {
  let a = seed >>> 0;
  return function random() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/**
 * 第 round 轮（1 基）的未提交组合文本。
 * 每轮一次输入，文本确定性增长；用字母/数字合成，避免任何真实输入数据。
 */
const COMPOSITION_ALPHABET = 'abcdefghijklmnopqrstuvwxyz0123456789';

export function compositionDraft(round) {
  const length = Math.max(0, Math.floor(round));
  let source = '';
  while (source.length < length) {
    source += COMPOSITION_ALPHABET;
  }
  return source.slice(0, length);
}

/**
 * 生成第 round 轮输入框选区状态 { start, end, direction, kind }。
 * 六类选区循环覆盖题面要求的“选区方向、选区起止”：
 *  - 折叠在末尾 / 折叠在开头
 *  - 正向选择尾部 / 反向选择尾部
 *  - 正向选择头部 / 反向整段选择
 * 所有区间均为合法的 0 <= start <= end <= draft.length。
 */
export function selectionForRound(round, draftLength) {
  const length = Math.max(0, draftLength);
  const kindIndex = (round - 1) % 6;
  switch (kindIndex) {
    case 0:
      return { start: length, end: length, direction: 'none', kind: 'caret-end' };
    case 1:
      return { start: 0, end: 0, direction: 'none', kind: 'caret-start' };
    case 2: {
      const start = Math.max(0, length - 2);
      return { start, end: length, direction: 'forward', kind: 'select-tail-forward' };
    }
    case 3: {
      const start = Math.max(0, length - 2);
      return { start, end: length, direction: 'backward', kind: 'select-tail-backward' };
    }
    case 4:
      return { start: 0, end: Math.min(3, length), direction: 'forward', kind: 'select-head-forward' };
    case 5:
      return { start: 0, end: length, direction: 'backward', kind: 'select-all-backward' };
    default:
      throw new Error('unreachable');
  }
}

/**
 * 构建一段确定性回放脚本。
 *
 * 每一轮严格包含：
 *  - moverId：本轮唯一被移动到队首的候选（主脚本中刻意选当前队首之外的项，
 *    因此每轮都是一次真实的顺序移动）；
 *  - orderBefore / orderAfter：轮换前后的完整业务编号顺序；
 *  - draft + selection：本轮输入后的未提交文本与选区；
 *  - focusId：本轮焦点所在项的业务编号。焦点沿业务编号升序逐轮移动
 *    （模 poolSize 回绕），即“焦点所在项按业务编号移动”，与列表展示位置无关。
 *
 * @returns {{pool: Array, initialOrder: string[], rounds: Array}}
 */
export function buildReplayScript({
  rounds = REPLAY_ROUNDS_SHORT,
  poolSize = POOL_SIZE,
  seed = DEFAULT_SEED,
  focusStride = 1,
} = {}) {
  if (!Number.isInteger(rounds) || rounds < 1) {
    throw new Error(`buildReplayScript: rounds 必须是 >=1 的整数，收到 ${rounds}`);
  }
  if (!Number.isInteger(poolSize) || poolSize < 1) {
    throw new Error(`buildReplayScript: poolSize 必须是 >=1 的整数，收到 ${poolSize}`);
  }
  if (!Number.isInteger(focusStride) || focusStride < 1) {
    throw new Error(`buildReplayScript: focusStride 必须是 >=1 的整数`);
  }

  const pool = createCandidatePool(poolSize);
  const firstOrder = initialOrder(pool);
  let order = firstOrder.slice();
  const random = mulberry32(seed);
  const scriptRounds = [];

  for (let round = 1; round <= rounds; round += 1) {
    const orderBefore = order.slice();

    // 每轮只有一个候选移到队首。池大小为 1 时它本来就在队首（边界情形）。
    let moverId;
    if (order.length === 1) {
      moverId = order[0];
    } else {
      // mIndex ∈ [1, length-1]，保证 mover 不是当前队首 => 真实移动。
      const mIndex = 1 + Math.floor(random() * (order.length - 1));
      moverId = order[mIndex];
    }
    order = moveToFront(order, moverId);

    const draft = compositionDraft(round);
    const selection = selectionForRound(round, draft.length);

    // 焦点按业务编号移动：第 round 轮落到业务序号 ((round-1)*stride mod n)+1。
    const focusBizNo = ((round - 1) * focusStride) % poolSize + 1;
    const focusId = businessId(focusBizNo);

    scriptRounds.push({
      round,
      moverId,
      orderBefore,
      orderAfter: order.slice(),
      draft,
      selection,
      focusId,
      focusBizNo,
    });
  }

  return { pool, initialOrder: firstOrder, rounds: scriptRounds };
}

/** 选区状态签名，用于测试确认选区在回放中确实发生变化。 */
export function selectionSignature(selection) {
  return `${selection.start}:${selection.end}:${selection.direction}`;
}
