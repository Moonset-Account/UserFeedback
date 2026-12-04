// 区间费率连接算子核心。
//
// 语义总览（区间一律半开 [start, end)）：
// 1. 每条用量按“祖先链上所有费率版本的端点”切出原子段；
// 2. 每个原子段在用量节点 -> 父节点 -> ... -> 根 的链上逐层查找该时刻的生效版本；
// 3. 同一层同一时刻有多个重叠版本时，取 revision 最高者（同 revision 取后录入者兜底）；
// 4. 命中 kind:'pause' 的显式暂停版本 => status='paused'，立即截停，不再向父层回退；
// 5. 链上没有任何覆盖版本 => status='unconfigured'，与 paused 分别输出、金额为 0；
// 6. 相邻原子段仅当“状态 + 命中版本 id”完全一致时才合并；
//    因此同价但来源不同（不同版本/不同层）的相邻切片会保留各自来源；
// 7. 用量总量按切片时长比例精确分摊，金额用 BigInt 分数计算后按配置舍入。

import {
  parseDecimal,
  formatFixed,
  roundRationalScaled,
  amountForSlice,
  allocatedQuantityForSlice,
  toEpochMs,
  toIso,
} from './exact.mjs';
import { buildTree } from './tree.mjs';

const DEFAULT_OPTIONS = {
  moneyDecimals: 2, // 金额保留小数位（结算舍入）
  quantityDecimals: 6, // 分摊用量展示小数位
  rounding: 'halfUp', // halfUp | halfEven | trunc
};

/**
 * 归一化一笔费率版本。
 * @param {object} input
 * @param {number} seq 引擎内录入序号（同 revision 重叠时的确定性兜底排序）
 */
export function normalizeRate(input, seq = 0) {
  if (!input || typeof input !== 'object') throw new Error('费率记录必须是对象');
  const id = input.id !== undefined && input.id !== null && String(input.id).trim() !== ''
    ? String(input.id)
    : `__rate_${seq}`;

  const kind =
    input.kind === 'pause' || input.type === 'pause' || input.paused === true
      ? 'pause'
      : 'price';

  const from = toEpochMs(input.effectiveFrom ?? input.from, `费率 ${id}.effectiveFrom`);
  const toRaw = input.effectiveTo ?? input.to ?? null;
  const to = toRaw === null || toRaw === undefined ? Infinity : toEpochMs(toRaw, `费率 ${id}.effectiveTo`);
  if (!(from < to)) {
    throw new Error(`费率 ${id} 的区间非法：要求 effectiveFrom < effectiveTo（半开 [from,to)），收到 [${from}, ${String(to)})`);
  }

  let revision = input.revision;
  if (revision === undefined || revision === null) revision = 0;
  if (typeof revision === 'string') {
    if (!/^[+-]?\d+$/.test(revision.trim())) throw new Error(`费率 ${id}.revision 必须是整数，收到 ${revision}`);
    revision = Number(revision);
  }
  if (!Number.isInteger(revision) || revision < 0) {
    throw new Error(`费率 ${id}.revision 必须是非负整数，收到 ${String(input.revision)}`);
  }

  let priceText = null;
  if (kind === 'price') {
    if (input.price === undefined || input.price === null) {
      throw new Error(`费率 ${id} 是计价版本但缺少 price；暂停费率请显式声明 { kind: 'pause' }`);
    }
    const p = parseDecimal(input.price, `费率 ${id}.price`);
    if (p.coeff < 0n) throw new Error(`费率 ${id}.price 不能为负`);
    priceText = formatFixed(p.coeff, p.scale);
  }

  return {
    seq,
    id,
    resourceId: String(input.resourceId),
    revision,
    kind,
    price: priceText,
    priceText,
    unit: input.unit === undefined ? null : String(input.unit),
    reason: input.reason === undefined ? null : String(input.reason),
    from,
    to,
  };
}

/** 归一化一条用量区间。 */
export function normalizeUsage(input) {
  if (!input || typeof input !== 'object') throw new Error('用量记录必须是对象');
  if (input.id === undefined || input.id === null || String(input.id).trim() === '') {
    throw new Error('用量记录缺少合法 id');
  }
  const id = String(input.id);
  if (input.resourceId === undefined || input.resourceId === null || String(input.resourceId).trim() === '') {
    throw new Error(`用量 ${id} 缺少 resourceId`);
  }
  const start = toEpochMs(input.start ?? input.usageStart, `用量 ${id}.start`);
  const end = toEpochMs(input.end ?? input.usageEnd, `用量 ${id}.end`);
  if (!(start < end)) {
    throw new Error(`用量 ${id} 的区间非法：要求 start < end（半开 [start,end)），收到 [${start}, ${end})`);
  }
  if (input.quantity === undefined || input.quantity === null) {
    throw new Error(`用量 ${id} 缺少 quantity（整条区间的消耗总量）`);
  }
  const q = parseDecimal(input.quantity, `用量 ${id}.quantity`);
  if (q.coeff < 0n) throw new Error(`用量 ${id}.quantity 不能为负`);
  return {
    id,
    resourceId: String(input.resourceId),
    start,
    end,
    quantityText: formatFixed(q.coeff, q.scale),
    unit: input.unit === undefined ? null : String(input.unit),
  };
}

function mergeOptions(options = {}) {
  return {
    moneyDecimals: options.moneyDecimals ?? DEFAULT_OPTIONS.moneyDecimals,
    quantityDecimals: options.quantityDecimals ?? DEFAULT_OPTIONS.quantityDecimals,
    rounding: options.rounding ?? DEFAULT_OPTIONS.rounding,
  };
}

function createContext({ resources = [], rates = [], usages = [], options = {} } = {}) {
  const opts = mergeOptions(options);
  const tree = buildTree(resources);
  const ratesByNode = new Map();
  const rateIds = new Set();
  let seq = 0;
  for (const raw of rates) {
    const rate = normalizeRate(raw, seq++);
    if (rateIds.has(rate.id)) throw new Error(`费率 id 重复：${rate.id}`);
    rateIds.add(rate.id);
    if (!tree.nodes.has(rate.resourceId)) {
      throw new Error(`费率 ${rate.id} 挂载的资源节点不存在：${rate.resourceId}`);
    }
    if (!ratesByNode.has(rate.resourceId)) ratesByNode.set(rate.resourceId, []);
    ratesByNode.get(rate.resourceId).push(rate);
  }
  const usageMap = new Map();
  for (const raw of usages) {
    const usage = normalizeUsage(raw);
    if (usageMap.has(usage.id)) throw new Error(`用量 id 重复：${usage.id}`);
    if (!tree.nodes.has(usage.resourceId)) {
      throw new Error(`用量 ${usage.id} 引用的资源节点不存在：${usage.resourceId}`);
    }
    usageMap.set(usage.id, usage);
  }
  return { opts, tree, ratesByNode, usages: usageMap };
}

/** 同一层在时刻 t 覆盖区间的版本中，修订号最高者（同号按录入 seq 兜底）。 */
function winningVersionAt(ratesAtLayer, t) {
  let best = null;
  for (const r of ratesAtLayer) {
    const covers = r.from <= t && (r.to === Infinity || t < r.to);
    if (!covers) continue;
    if (best === null) {
      best = r;
    } else if (r.revision !== best.revision) {
      if (r.revision > best.revision) best = r;
    } else if (r.seq > best.seq) {
      best = r;
    }
  }
  return best;
}

function buildSource(rate, layerId, tree) {
  const layer = tree.nodes.get(layerId);
  return {
    rateId: rate.id,
    revision: rate.revision,
    kind: rate.kind,
    resourceId: layerId,
    layerId,
    layerName: layer?.name ?? layerId,
    layerPath: tree.pathOf(layerId), // 根 -> 命中层
    price: rate.kind === 'price' ? rate.priceText : null,
    unit: rate.unit,
    reason: rate.reason,
    effectiveFrom: rate.from,
    effectiveTo: rate.to === Infinity ? null : rate.to,
    effectiveFromIso: toIso(rate.from),
    effectiveToIso: rate.to === Infinity ? null : toIso(rate.to),
  };
}

function resolveDecisionAt(chain, t, ratesByNode, tree) {
  for (const layerId of chain) {
    const winner = winningVersionAt(ratesByNode.get(layerId) ?? [], t);
    if (!winner) continue; // 该层在 t 无配置 -> 继续向父层回退
    if (winner.kind === 'pause') {
      return { status: 'paused', source: buildSource(winner, layerId, tree) };
    }
    return { status: 'priced', source: buildSource(winner, layerId, tree) };
  }
  return { status: 'unconfigured', source: null };
}

function decisionKey(decision) {
  return `${decision.status}|${decision.source ? decision.source.rateId : '-'}`;
}

/**
 * 对单条已归一化用量执行切片连接，返回完整结算对象。
 * @param {ReturnType<normalizeUsage>} usage
 * @param {object} ctx createContext 产出的上下文
 */
export function computeSettlementForUsage(usage, ctx) {
  const { tree, ratesByNode, opts } = ctx;
  const chain = tree.chainOf(usage.resourceId); // 最近层 -> 根

  // 收集链上所有费率版本端点作为候选切分点（只保留落在用量内部的）。
  const pointSet = new Set([usage.start, usage.end]);
  for (const layerId of chain) {
    for (const r of ratesByNode.get(layerId) ?? []) {
      if (r.from > usage.start && r.from < usage.end) pointSet.add(r.from);
      if (r.to !== Infinity && r.to > usage.start && r.to < usage.end) pointSet.add(r.to);
    }
  }
  const boundaries = [...pointSet].sort((a, b) => a - b);

  // 逐原子段求决策，并按 (status, sourceRateId) 合并相邻同决策段。
  const merged = [];
  for (let i = 0; i < boundaries.length - 1; i += 1) {
    const segStart = boundaries[i];
    const segEnd = boundaries[i + 1];
    if (segEnd <= segStart) continue;
    const decision = resolveDecisionAt(chain, segStart, ratesByNode, tree);
    const key = decisionKey(decision);
    const last = merged[merged.length - 1];
    if (last && last.key === key) {
      last.end = segEnd;
    } else {
      merged.push({ start: segStart, end: segEnd, key, decision });
    }
  }

  const totalDurationMs = usage.end - usage.start;
  const slices = [];
  let roundedTotalScaled = 0n; // 各切片舍入后金额之和（moneyDecimals 定点）
  let exactSumN = 0n;
  let exactSumD = 1n; // 各切片未舍入金额分数之和

  merged.forEach((seg, index) => {
    const durationMs = seg.end - seg.start;
    const base = {
      sliceId: `${usage.id}#${seg.start}-${seg.end}#${seg.decision.status}#${seg.decision.source?.rateId ?? 'none'}`,
      index,
      start: seg.start,
      end: seg.end,
      startIso: toIso(seg.start),
      endIso: toIso(seg.end),
      durationMs,
      status: seg.decision.status,
      source: seg.decision.source,
    };

    const quantity = allocatedQuantityForSlice({
      quantity: usage.quantityText,
      sliceDurationMs: durationMs,
      totalDurationMs,
      quantityDecimals: opts.quantityDecimals,
      rounding: opts.rounding,
    });

    let amount;
    let amountScaled;
    let numerator;
    let denominator;
    if (seg.decision.status === 'priced') {
      const calc = amountForSlice({
        price: seg.decision.source.price,
        quantity: usage.quantityText,
        sliceDurationMs: durationMs,
        totalDurationMs,
        moneyDecimals: opts.moneyDecimals,
        rounding: opts.rounding,
      });
      amount = calc.amount;
      amountScaled = calc.amountScaled;
      numerator = calc.numerator;
      denominator = calc.denominator;
      roundedTotalScaled += amountScaled;
      // 精确分数累加（有理数加法后约分）
      const n = exactSumN * denominator + numerator * exactSumD;
      const d = exactSumD * denominator;
      const g = gcdBigInt(n < 0n ? -n : n, d);
      exactSumN = n / g;
      exactSumD = d / g;
    } else {
      amount = formatFixed(0n, opts.moneyDecimals);
      amountScaled = 0n;
      numerator = 0n;
      denominator = 1n;
    }

    slices.push({
      ...base,
      unitPrice: seg.decision.status === 'priced' ? seg.decision.source.price : null,
      quantity,
      amount,
      amountRational: { numerator: numerator.toString(), denominator: denominator.toString() },
    });
  });

  const counts = { priced: 0, paused: 0, unconfigured: 0 };
  for (const s of slices) counts[s.status] += 1;

  const totalAmount = formatFixed(roundedTotalScaled, opts.moneyDecimals);
  const exactRounded = roundRationalScaled(exactSumN, exactSumD, opts.moneyDecimals, opts.rounding);
  const totalAmountExact = formatFixed(exactRounded, opts.moneyDecimals);

  return {
    usageId: usage.id,
    resourceId: usage.resourceId,
    resourcePath: tree.pathOf(usage.resourceId),
    start: usage.start,
    end: usage.end,
    startIso: toIso(usage.start),
    endIso: toIso(usage.end),
    durationMs: totalDurationMs,
    quantity: usage.quantityText,
    quantityUnit: usage.unit,
    slices,
    sliceCount: slices.length,
    counts,
    totalAmount,
    totalAmountExact,
  };
}

function gcdBigInt(a, b) {
  let x = a < 0n ? -a : a;
  let y = b < 0n ? -b : b;
  while (y !== 0n) [x, y] = [y, x % y];
  return x === 0n ? 1n : x;
}

function compareSettlements(a, b) {
  if (a.start !== b.start) return a.start < b.start ? -1 : 1;
  if (a.end !== b.end) return a.end < b.end ? -1 : 1;
  if (a.usageId !== b.usageId) return a.usageId < b.usageId ? -1 : 1;
  return 0;
}

function buildResult(settlements, opts) {
  const totals = {
    usageCount: settlements.length,
    sliceCount: 0,
    pricedSlices: 0,
    pausedSlices: 0,
    unconfiguredSlices: 0,
    totalAmount: formatFixed(0n, opts.moneyDecimals),
    totalAmountExact: formatFixed(0n, opts.moneyDecimals),
  };
  let amountAcc = 0n;
  let exactAcc = 0n;
  for (const s of settlements) {
    totals.sliceCount += s.sliceCount;
    totals.pricedSlices += s.counts.priced;
    totals.pausedSlices += s.counts.paused;
    totals.unconfiguredSlices += s.counts.unconfigured;
    amountAcc += parseDecimal(s.totalAmount, 'totalAmount').coeff;
    exactAcc += parseDecimal(s.totalAmountExact, 'totalAmountExact').coeff;
  }
  totals.totalAmount = formatFixed(amountAcc, opts.moneyDecimals);
  totals.totalAmountExact = formatFixed(exactAcc, opts.moneyDecimals);
  return { ok: true, options: { ...opts }, settlements, totals };
}

/**
 * 纯函数入口：一次性完成整批结算（输入顺序任意）。
 * @param {object} input
 * @param {Array} input.resources 资源树节点
 * @param {Array} input.rates 费率版本（顺序任意，可含历史修订）
 * @param {Array} input.usages 用量区间（顺序任意）
 * @param {object} [input.options] 舍入配置
 * @returns {{ ok:true, options:object, settlements:Array, totals:object }}
 */
export function settleAll(input = {}) {
  const ctx = createContext(input);
  const settlements = [...ctx.usages.values()].map((u) => computeSettlementForUsage(u, ctx));
  settlements.sort(compareSettlements);
  return buildResult(settlements, ctx.opts);
}

/**
 * 纯函数入口：只计算单条用量的切片（适合嵌入已有管线）。
 * @returns {Array<object>} 切片数组
 */
export function computeSlicesForUsage({ resources, rates, usage, options } = {}) {
  const ctx = createContext({ resources, rates, usages: [usage], options });
  const normalized = normalizeUsage(usage);
  return computeSettlementForUsage(normalized, ctx).slices;
}

// ---- 增量 diff ----

/** 切片身份：时间范围 + 结算状态 + 命中版本。身份相同视为同一切片。 */
export function sliceIdentity(slice) {
  return `${slice.start}|${slice.end}|${slice.status}|${slice.source ? slice.source.rateId : '-'}`;
}

/** 切片计费指纹：身份相同但金额/分摊量变化时可检出 modified。 */
export function sliceFingerprint(slice) {
  return JSON.stringify([
    slice.start,
    slice.end,
    slice.status,
    slice.source ? slice.source.rateId : null,
    slice.source ? slice.source.revision : null,
    slice.amount,
    slice.quantity,
  ]);
}

/**
 * 对比同一用量的新旧结算，输出切片级增/删/改/不变。
 * @param {object|null} oldSettlement
 * @param {object} newSettlement
 */
export function diffSettlements(oldSettlement, newSettlement) {
  const oldSlices = oldSettlement?.slices ?? [];
  const newSlices = newSettlement.slices;
  const oldMap = new Map(oldSlices.map((s) => [sliceIdentity(s), s]));
  const newMap = new Map(newSlices.map((s) => [sliceIdentity(s), s]));

  const unchangedSlices = [];
  const addedSlices = [];
  const removedSlices = [];
  const modifiedPairs = [];

  for (const ns of newSlices) {
    const key = sliceIdentity(ns);
    const os = oldMap.get(key);
    if (!os) {
      addedSlices.push(ns);
    } else if (sliceFingerprint(os) !== sliceFingerprint(ns)) {
      modifiedPairs.push({ before: os, after: ns });
    } else {
      unchangedSlices.push(ns);
    }
  }
  for (const os of oldSlices) {
    if (!newMap.has(sliceIdentity(os))) removedSlices.push(os);
  }

  const changes = [
    ...addedSlices.map((after) => ({ type: 'added', after })),
    ...removedSlices.map((before) => ({ type: 'removed', before })),
    ...modifiedPairs.map(({ before, after }) => ({ type: 'modified', before, after })),
  ];
  return {
    changed: changes.length > 0,
    unchangedSlices,
    addedSlices,
    removedSlices,
    modifiedPairs,
    changes,
  };
}

function intervalsOverlap(usage, rate) {
  // 半开区间相交判定：u.start < rate.to && rate.from < u.end
  return usage.start < rate.to && rate.from < usage.end;
}

/**
 * 有状态算子：持有资源树/费率/用量与已结算缓存，
 * 支持乱序输入、事后插入历史修订，并只重算受影响用量、只返回发生变化的切片。
 */
export class IntervalBilling {
  /**
   * @param {object} options
   * @param {Array} options.resources 资源树
   * @param {Array} [options.rates] 初始费率版本（任意顺序）
   * @param {Array} [options.usages] 初始用量（任意顺序）
   * @param {object} [options.options] 舍入配置 { moneyDecimals, quantityDecimals, rounding }
   */
  constructor(options = {}) {
    this._config = options;
    this.opts = mergeOptions(options.options ?? {});
    this.tree = buildTree(options.resources ?? []);
    this.ratesByNode = new Map();
    this.rateIds = new Set();
    this.usages = new Map();
    this._rateSeq = 0;
    this._cache = new Map();

    for (const raw of options.rates ?? []) this._indexRate(raw);
    for (const raw of options.usages ?? []) this._indexUsage(raw);
  }

  _context() {
    return { opts: this.opts, tree: this.tree, ratesByNode: this.ratesByNode, usages: this.usages };
  }

  _indexRate(raw) {
    const rate = normalizeRate(raw, this._rateSeq);
    this._rateSeq += 1;
    if (this.rateIds.has(rate.id)) throw new Error(`费率 id 重复：${rate.id}`);
    if (!this.tree.nodes.has(rate.resourceId)) {
      throw new Error(`费率 ${rate.id} 挂载的资源节点不存在：${rate.resourceId}`);
    }
    this.rateIds.add(rate.id);
    if (!this.ratesByNode.has(rate.resourceId)) this.ratesByNode.set(rate.resourceId, []);
    this.ratesByNode.get(rate.resourceId).push(rate);
    return rate;
  }

  _indexUsage(raw) {
    const usage = normalizeUsage(raw);
    if (this.usages.has(usage.id)) throw new Error(`用量 id 重复：${usage.id}`);
    if (!this.tree.nodes.has(usage.resourceId)) {
      throw new Error(`用量 ${usage.id} 引用的资源节点不存在：${usage.resourceId}`);
    }
    this.usages.set(usage.id, usage);
    return usage;
  }

  /** 全量结算（按当前所有费率/用量重算并刷新缓存）。 */
  settle() {
    const settlements = [];
    for (const usage of this.usages.values()) {
      const settlement = computeSettlementForUsage(usage, this._context());
      this._cache.set(usage.id, settlement);
      settlements.push(settlement);
    }
    settlements.sort(compareSettlements);
    return buildResult(settlements, this.opts);
  }

  /** 取单条用量的最新结算（未结算过则按需计算并缓存）。 */
  getSettlement(usageId) {
    if (!this.usages.has(usageId)) throw new Error(`用量不存在：${usageId}`);
    if (!this._cache.has(usageId)) {
      this._cache.set(usageId, computeSettlementForUsage(this.usages.get(usageId), this._context()));
    }
    return this._cache.get(usageId);
  }

  /** 追加一条用量（新增用量不影响既有缓存）。 */
  addUsage(raw) {
    const usage = this._indexUsage(raw);
    const settlement = computeSettlementForUsage(usage, this._context());
    this._cache.set(usage.id, settlement);
    return settlement;
  }

  /**
   * 事后插入一笔费率版本（典型场景：补录一笔历史修订，revision 可高于/低于既有版本）。
   *
   * 影响范围判定：费率挂载层 L 的子树内（含 L 自身）的用量，且用量区间与新费率区间相交。
   * 仅这些用量会被重算；再通过切片身份 diff，只把真正变化的切片放入 affectedSlices。
   * 父层改价时，被子层（更近的层）覆盖的切片因身份不变而进入 unchangedSlices，不会被重取。
   *
   * @param {object} rate 费率版本
   * @returns {{
   *   insertedRate: object,
   *   candidateUsageIds: string[],
   *   affectedUsageIds: string[],
   *   changed: boolean,
   *   changes: Array,
   *   affectedSlices: Array<object>,
   *   recomputed: Array<object>
   * }}
   */
  insertRateVersion(rate) {
    const insertedRate = this._indexRate(rate);

    const candidateUsageIds = [];
    for (const usage of this.usages.values()) {
      const chain = this.tree.chainOf(usage.resourceId);
      if (chain.includes(insertedRate.resourceId) && intervalsOverlap(usage, insertedRate)) {
        candidateUsageIds.push(usage.id);
      }
    }

    const recomputed = [];
    const changes = [];
    const affectedSlices = [];
    const affectedUsageIds = [];

    for (const usageId of candidateUsageIds) {
      const oldSettlement = this._cache.get(usageId) ?? null;
      const nextSettlement = computeSettlementForUsage(this.usages.get(usageId), this._context());
      this._cache.set(usageId, nextSettlement);

      const diff = diffSettlements(oldSettlement, nextSettlement);
      recomputed.push({ usageId, changed: diff.changed, ...diff });

      if (diff.changed) {
        affectedUsageIds.push(usageId);
        for (const change of diff.changes) {
          changes.push({ usageId, ...change });
        }
        affectedSlices.push(...diff.addedSlices, ...diff.modifiedPairs.map((p) => p.after));
      }
    }

    return {
      insertedRate,
      candidateUsageIds,
      affectedUsageIds,
      changed: changes.length > 0,
      changes,
      affectedSlices,
      recomputed,
    };
  }
}
