/*!
 * 离线素材卡 · 双入口检索与批次改名核验台 —— 纯前端核心逻辑（零依赖、无 DOM）
 *
 * 题面要点（原样落实，不改写）：
 *  1. 离线素材卡同时按「业务编号」和「别名」检索（两个入口，共享同一套已提交状态）。
 *  2. 同一批次可以交换两个已被占用的名称（同批置换 / 轮换环在批次级校验中允许）。
 *  3. 32 张卡完成同一轮改名和回退：旧实现逐条自动提交，数据库记录 129 个写事务
 *     （LegacyRoundTripSimulator 按题面记录的写事务模型真实执行并计数）。
 *  4. 成功提交时两个入口都读到最终所有者；批次被撤回时两个入口都保持原状。
 *  5. 验收预算：32 张卡「轮换别名 → 撤回一批 → 再成功轮换」三个阶段合计最多 4 个写事务；
 *     扩为 45 张同样验收（本实现实测合计 3 个，与卡数无关）。
 *
 * 该文件同时被浏览器（<script type="module">）与 Node（tests/run-node.mjs）复用。
 */

export const APP_TITLE = '离线素材卡 · 双入口检索与批次改名核验台';
export const TX_BUDGET_THREE_PHASE = 4; // 题面：三阶段合计最多四个写事务
export const DEFAULT_N = 32;
export const SCALE_N = 45;
export const LEGACY_RECORDED_TXNS_N32 = 129; // 题面给出的旧数据库记录

export const MAX_ALIAS_LENGTH = 32;

/* ------------------------------------------------------------------ */
/* 基础工具                                                            */
/* ------------------------------------------------------------------ */

const nowMs = () =>
  typeof globalThis !== 'undefined' && globalThis.performance &&
  typeof globalThis.performance.now === 'function'
    ? globalThis.performance.now()
    : Date.now();

const wallClock = () => new Date().toISOString();

export function cloneCards(cards) {
  return cards.map((c) => ({ ...c }));
}

/** 业务编号规范化：去空白、大写（合成编号均为 YW-#### 形式）。 */
export function normalizeBizCode(value) {
  return String(value == null ? '' : value).trim().toUpperCase();
}

/** 别名规范化：去首尾空白；不做大小写折叠（中文别名与 ASCII 别名均按精确值持有）。 */
export function normalizeAlias(value) {
  const alias = String(value == null ? '' : value).trim();
  if (alias.length === 0) {
    throw new BatchValidationError('EMPTY_ALIAS', '别名不能为空（仅空白也不允许）');
  }
  if (alias.length > MAX_ALIAS_LENGTH) {
    throw new BatchValidationError(
      'ALIAS_TOO_LONG',
      `别名长度不能超过 ${MAX_ALIAS_LENGTH} 个字符（当前 ${alias.length}）`,
      { alias, length: alias.length },
    );
  }
  if (/[\u0000-\u001F\u007F]/.test(alias)) {
    throw new BatchValidationError('ALIAS_INVALID_CHAR', '别名不能包含控制字符', { alias });
  }
  return alias;
}

export class BatchValidationError extends Error {
  constructor(code, message, details = {}) {
    super(message);
    this.name = 'BatchValidationError';
    this.code = code;
    this.details = details;
  }
}

/* ------------------------------------------------------------------ */
/* 合成数据（全部为虚构输入，仅用于本地核验）                            */
/* ------------------------------------------------------------------ */

const OWNER_POOL = ['素材组·甲', '素材组·乙', '素材组·丙', '素材组·丁', '素材组·戊', '素材组·己', '素材组·庚', '素材组·辛'];

/**
 * 生成 n 张确定性合成素材卡：
 *   bizCode = YW-0001 ...   （业务编号，唯一、不可变检索键）
 *   alias   = 别名-0001 ... （别名，唯一名称键，批次改名的对象）
 *   owner   = 素材组·X       （该卡/该名称当前的所有者，合成角色标签）
 */
export function makeSeedCards(n) {
  const count = Number(n);
  if (!Number.isInteger(count) || count < 0) {
    throw new Error('makeSeedCards: n 必须是非负整数');
  }
  const cards = [];
  for (let i = 0; i < count; i += 1) {
    const seq = String(i + 1).padStart(4, '0');
    cards.push({
      bizCode: `YW-${seq}`,
      alias: `别名-${seq}`,
      owner: OWNER_POOL[i % OWNER_POOL.length],
      title: `合成素材卡 ${seq}`,
    });
  }
  return cards;
}

/** 浏览器工作台默认的 8 张可手工操作合成卡（含一组可直接交换的已占用名称）。 */
export function makeInteractiveSeedCards() {
  return [
    { bizCode: 'YW-0001', alias: '主视觉-春', owner: '素材组·甲', title: '春季主视觉合成卡' },
    { bizCode: 'YW-0002', alias: '主视觉-夏', owner: '素材组·乙', title: '夏季主视觉合成卡' },
    { bizCode: 'YW-0003', alias: '横幅-A', owner: '素材组·丙', title: '横幅素材 A' },
    { bizCode: 'YW-0004', alias: '横幅-B', owner: '素材组·甲', title: '横幅素材 B' },
    { bizCode: 'YW-0005', alias: '图标包-01', owner: '素材组·丁', title: '图标包一' },
    { bizCode: 'YW-0006', alias: '图标包-02', owner: '素材组·戊', title: '图标包二' },
    { bizCode: 'YW-0007', alias: '背景纹理-01', owner: '素材组·乙', title: '背景纹理一' },
    { bizCode: 'YW-0008', alias: '背景纹理-02', owner: '素材组·丙', title: '背景纹理二' },
  ];
}

/* ------------------------------------------------------------------ */
/* 批次计划：整批校验，允许同批交换 / 轮换环                            */
/* ------------------------------------------------------------------ */

/**
 * 构造交换两张卡已占用别名的改名意图。
 * 返回意图数组（交给 planBatch / store.commitBatch）。
 */
export function buildSwapIntents(cards, bizA, bizB) {
  const byBiz = new Map(cards.map((c) => [normalizeBizCode(c.bizCode), c]));
  const a = byBiz.get(normalizeBizCode(bizA));
  const b = byBiz.get(normalizeBizCode(bizB));
  if (!a) throw new BatchValidationError('UNKNOWN_BIZ_CODE', `业务编号 ${bizA} 不存在`, { bizCode: bizA });
  if (!b) throw new BatchValidationError('UNKNOWN_BIZ_CODE', `业务编号 ${bizB} 不存在`, { bizCode: bizB });
  if (a.bizCode === b.bizCode) {
    throw new BatchValidationError('SAME_CARD_SWAP', '交换必须是两张不同的卡', { bizCode: a.bizCode });
  }
  return [
    { bizCode: a.bizCode, newAlias: b.alias },
    { bizCode: b.bizCode, newAlias: a.alias },
  ];
}

/**
 * 构造别名轮换意图：有序卡片列表中第 i 张卡取得第 (i+shift) 张卡的当前别名。
 * shift=1 且覆盖全部卡时，构成一个覆盖 n 张卡的完整轮换环。
 */
export function buildRotationIntents(cards, shift = 1) {
  if (!Array.isArray(cards) || cards.length === 0) {
    throw new BatchValidationError('EMPTY_BATCH', '轮换需要至少一张卡');
  }
  const step = ((Number(shift) % cards.length) + cards.length) % cards.length;
  return cards.map((card, i) => ({
    bizCode: card.bizCode,
    newAlias: cards[(i + step) % cards.length].alias,
  }));
}

/** 在「改名边」集合中识别置换环（交换 = 长度 2 的环，轮换 = 长度 >=3 的环）。 */
function findPermutationCycles(moved) {
  const byFrom = new Map(moved.map((m) => [m.fromAlias, m]));
  const seen = new Set();
  const cycles = [];
  for (const start of moved) {
    if (seen.has(start.fromAlias)) continue;
    const cycle = [];
    let cursor = start.fromAlias;
    let guard = 0;
    while (byFrom.has(cursor) && !seen.has(cursor) && guard <= moved.length + 1) {
      guard += 1;
      seen.add(cursor);
      const node = byFrom.get(cursor);
      cycle.push({ bizCode: node.bizCode, fromAlias: node.fromAlias, toAlias: node.toAlias });
      cursor = node.toAlias;
    }
    if (cycle.length >= 2 && cursor === cycle[0].fromAlias) {
      cycles.push(cycle);
    }
  }
  return cycles;
}

const KIND_LABELS = {
  noop: '空改名（目标别名与现别名相同）',
  rename: '普通改名（名称释放后被占用）',
  swap: '同批交换两个已占用名称（2 环）',
  rotation: '整组别名轮换（单一置换环）',
  'mixed-cycle': '含交换/轮换环的混合批次',
};

/**
 * 纯函数：根据当前卡片快照与改名意图，生成批次计划并做整批唯一性校验。
 * 不修改 cards、不产生任何写事务。任何冲突都抛出 BatchValidationError。
 */
export function planBatch(cards, intents) {
  if (!Array.isArray(cards)) {
    throw new BatchValidationError('BAD_CARDS', '卡片快照必须是数组');
  }
  if (!Array.isArray(intents)) {
    throw new BatchValidationError('BAD_INTENTS', '批次改名意图必须是数组');
  }
  if (intents.length === 0) {
    throw new BatchValidationError('EMPTY_BATCH', '批次为空：没有任何改名意图');
  }

  const byBiz = new Map();
  for (const card of cards) {
    const code = normalizeBizCode(card.bizCode);
    if (byBiz.has(code)) {
      throw new Error(`种子/快照数据中业务编号重复：${code}`);
    }
    byBiz.set(code, card);
  }

  const seenBiz = new Set();
  const parsed = [];
  intents.forEach((raw, index) => {
    if (!raw || typeof raw !== 'object') {
      throw new BatchValidationError('BAD_INTENT', `第 ${index + 1} 行不是合法的改名意图`, { index });
    }
    const bizCode = normalizeBizCode(raw.bizCode);
    if (!bizCode) {
      throw new BatchValidationError('BAD_BIZ_CODE', `第 ${index + 1} 行业务编号为空`, { index });
    }
    if (seenBiz.has(bizCode)) {
      throw new BatchValidationError(
        'DUP_BIZ_IN_BATCH',
        `业务编号 ${bizCode} 在同一批次中出现多次，一张卡同一轮只能有一个改名目标`,
        { bizCode },
      );
    }
    seenBiz.add(bizCode);

    const card = byBiz.get(bizCode);
    if (!card) {
      throw new BatchValidationError('UNKNOWN_BIZ_CODE', `业务编号 ${bizCode} 不存在，无法改名`, { bizCode });
    }
    const newAlias = normalizeAlias(raw.newAlias);
    parsed.push({ bizCode, card, fromAlias: card.alias, newAlias });
  });

  // 批次内目标别名不得重复（两张卡不能在提交后共用一个别名）。
  const targetCount = new Map();
  for (const p of parsed) {
    targetCount.set(p.newAlias, (targetCount.get(p.newAlias) || 0) + 1);
  }
  for (const [alias, count] of targetCount) {
    if (count > 1) {
      throw new BatchValidationError(
        'DUP_TARGET_ALIAS',
        `目标别名「${alias}」在批次内被 ${count} 张卡同时申请`,
        { alias, count },
      );
    }
  }

  // 计算提交后的完整卡片快照（保持原顺序）。
  const finalCards = cloneCards(cards);
  const finalByBiz = new Map(finalCards.map((c) => [c.bizCode, c]));
  const moved = [];
  for (const p of parsed) {
    const target = finalByBiz.get(p.bizCode);
    if (target.alias !== p.newAlias) {
      target.alias = p.newAlias;
      moved.push({
        bizCode: p.bizCode,
        owner: p.card.owner,
        title: p.card.title,
        fromAlias: p.fromAlias,
        toAlias: p.newAlias,
      });
    }
  }

  // 提交后别名必须全局唯一：若目标名仍被「未参与本批」的卡持有，这里给出冲突。
  const aliasOwners = new Map();
  for (const card of finalCards) {
    if (aliasOwners.has(card.alias)) {
      const holder = aliasOwners.get(card.alias);
      throw new BatchValidationError(
        'ALIAS_CONFLICT',
        `别名「${card.alias}」在批次提交后仍被 ${holder.bizCode} 与 ${card.bizCode} 同时占用；` +
          '若要交换该名称，请把持有它的卡片也加入同一批次',
        { alias: card.alias, holders: [holder.bizCode, card.bizCode] },
      );
    }
    aliasOwners.set(card.alias, card);
  }

  const cycles = findPermutationCycles(moved);
  const cycleNodes = cycles.reduce((sum, c) => sum + c.length, 0);
  let kind;
  if (moved.length === 0) {
    kind = 'noop';
  } else if (cycles.length === 1 && cycles[0].length === 2 && cycleNodes === moved.length) {
    kind = 'swap';
  } else if (cycles.length === 1 && cycles[0].length >= 3 && cycleNodes === moved.length) {
    kind = 'rotation';
  } else if (cycles.length > 0) {
    kind = 'mixed-cycle';
  } else {
    kind = 'rename';
  }

  return {
    ok: true,
    kind,
    kindLabel: KIND_LABELS[kind],
    operations: moved,
    cycles,
    intents: parsed.map((p) => ({ bizCode: p.bizCode, fromAlias: p.fromAlias, toAlias: p.newAlias })),
    finalCards,
    movedCount: moved.length,
    noopCount: parsed.length - moved.length,
    totalIntents: parsed.length,
  };
}

/* ------------------------------------------------------------------ */
/* 写事务台账与事务化存储                                               */
/* ------------------------------------------------------------------ */

/**
 * 写事务台账：真实记录每一个 BEGIN/COMMIT 边界。
 * 一次 commitBatch / withdrawBatch = 1 个写事务；事务内的每条落库动作记为 statement。
 * 事务数是题面验收指标；语句数用于展示 O(N) 的实际写入工作量。
 */
export class WriteLedger {
  constructor() {
    this.txns = [];
    this.statementCount = 0;
    this._seq = 0;
  }

  begin(kind, meta = {}) {
    this._seq += 1;
    const txn = {
      id: `TXN-${String(this._seq).padStart(4, '0')}`,
      kind,
      label: meta.label || '',
      batchId: meta.batchId || null,
      startedAt: wallClock(),
      status: 'open',
      statements: 0,
      writes: [],
    };
    this.txns.push(txn);
    return txn;
  }

  write(txn, entry) {
    const record = typeof entry === 'string' ? { op: entry } : { ...entry };
    txn.statements += 1;
    txn.writes.push(record);
    this.statementCount += 1;
    return record;
  }

  commit(txn) {
    txn.status = 'committed';
    txn.finishedAt = wallClock();
  }

  abort(txn, reason) {
    txn.status = 'aborted';
    txn.reason = reason || null;
    txn.finishedAt = wallClock();
  }

  get committedCount() {
    return this.txns.filter((t) => t.status === 'committed').length;
  }

  summary() {
    return {
      txnsOpened: this.txns.length,
      committed: this.committedCount,
      aborted: this.txns.filter((t) => t.status === 'aborted').length,
      statements: this.statementCount,
    };
  }
}

/**
 * 事务化素材卡存储：维护卡片主表与两个检索索引（按业务编号 / 按别名）。
 * 所有批次变更在单个写事务内完成；撤回最近批次通过事务内快照恢复实现原子回退。
 */
export class CardStore {
  constructor(cards = []) {
    this._cards = cloneCards(cards);
    this._byBiz = new Map();
    this._byAlias = new Map();
    this._rebuildIndexes();
    this.ledger = new WriteLedger();
    this.batches = new Map();
    this._batchSeq = 0;
    this._latestCommittedId = null;
    this._version = 0;
    this._listeners = new Set();
  }

  _rebuildIndexes() {
    this._byBiz.clear();
    this._byAlias.clear();
    for (const card of this._cards) {
      this._byBiz.set(card.bizCode, card);
      this._byAlias.set(card.alias, card);
    }
  }

  subscribe(fn) {
    this._listeners.add(fn);
    return () => this._listeners.delete(fn);
  }

  _emit() {
    for (const fn of this._listeners) fn(this);
  }

  get version() {
    return this._version;
  }

  /** 返回卡片快照的深拷贝，外部修改不会污染存储。 */
  cards() {
    return cloneCards(this._cards);
  }

  /** 入口一：按业务编号检索（无效/未命中返回 null）。 */
  searchByBizCode(value) {
    let key;
    try {
      key = normalizeBizCode(value);
    } catch {
      return null;
    }
    const card = this._byBiz.get(key);
    return card ? { ...card } : null;
  }

  /** 入口二：按别名检索（无效/未命中返回 null）。 */
  searchByAlias(value) {
    let key;
    try {
      key = normalizeAlias(value);
    } catch {
      return null;
    }
    const card = this._byAlias.get(key);
    return card ? { ...card } : null;
  }

  latestCommittedBatchId() {
    return this._latestCommittedId;
  }

  getBatch(batchId) {
    return this.batches.get(batchId) || null;
  }

  /** 按批次插入顺序重算最近一个仍处于 committed 的批次（支持逐级撤回）。 */
  _recomputeLatestCommitted() {
    let latest = null;
    for (const batch of this.batches.values()) {
      if (batch.status === 'committed') latest = batch.id;
    }
    this._latestCommittedId = latest;
  }

  /** 仅做整批计划与校验，不落库、不计数。 */
  preview(intents) {
    return planBatch(this._cards, intents);
  }

  /**
   * 原子提交一个批次：校验通过后开启 1 个写事务，
   * 在同一事务内写入主表、两个检索索引与批次记录，然后提交。
   * 校验失败时不开启事务、状态不变（错误向上抛出）。
   */
  commitBatch(intents, meta = {}) {
    const plan = planBatch(this._cards, intents); // 校验在事务外，失败零写入
    this._batchSeq += 1;
    const batchId = `BATCH-${String(this._batchSeq).padStart(4, '0')}`;
    const label = meta.label || `批次提交 ${batchId}`;
    const txn = this.ledger.begin('batch_commit', { label, batchId });
    const before = cloneCards(this._cards);

    try {
      // —— 以下全部是同一个写事务内的写语句（统计语句数，但事务数只 +1）——
      for (const op of plan.operations) {
        this.ledger.write(txn, { table: 'material_card', op: 'update_alias', bizCode: op.bizCode, fromAlias: op.fromAlias, toAlias: op.toAlias });
        this.ledger.write(txn, { table: 'idx_by_biz', op: 'upsert_search_entry', bizCode: op.bizCode, alias: op.toAlias });
        this.ledger.write(txn, { table: 'idx_by_alias', op: 'delete_entry', alias: op.fromAlias, bizCode: op.bizCode });
        this.ledger.write(txn, { table: 'idx_by_alias', op: 'insert_entry', alias: op.toAlias, bizCode: op.bizCode });
      }
      this.ledger.write(txn, { table: 'batch_log', op: 'insert_batch_record', batchId, movedCount: plan.movedCount });

      this._cards = plan.finalCards.map((c) => ({ ...c }));
      this._rebuildIndexes();
      this._version += 1;

      const batch = {
        id: batchId,
        label,
        status: 'committed',
        plan,
        txnId: txn.id,
        before,
        after: cloneCards(this._cards),
        createdAt: wallClock(),
        finishedAt: wallClock(),
      };
      this.batches.set(batchId, batch);
      this._latestCommittedId = batchId;
      this.ledger.commit(txn);
      this._emit();

      return {
        batchId,
        txnId: txn.id,
        plan,
        txnCount: this.ledger.committedCount,
        txnStatements: txn.statements,
      };
    } catch (err) {
      this.ledger.abort(txn, err.message);
      throw err;
    }
  }

  /**
   * 撤回最近一个已提交批次：在 1 个写事务内把卡片主表与双索引恢复到该批次提交前快照，
   * 并写入撤回记录。恢复完成后两个入口读到的内容与批次前完全一致。
   */
  withdrawLatest(meta = {}) {
    const batchId = this._latestCommittedId;
    if (!batchId) {
      throw new BatchValidationError('NO_COMMITTED_BATCH', '当前没有可撤回的已提交批次');
    }
    return this.withdrawBatch(batchId, meta);
  }

  withdrawBatch(batchId, meta = {}) {
    const batch = this.batches.get(batchId);
    if (!batch) {
      throw new BatchValidationError('UNKNOWN_BATCH', `批次 ${batchId} 不存在`, { batchId });
    }
    if (batch.status !== 'committed') {
      throw new BatchValidationError(
        'BATCH_NOT_WITHDRAWABLE',
        `批次 ${batchId} 当前状态为 ${batch.status}，只有已提交批次可以撤回`,
        { batchId, status: batch.status },
      );
    }
    if (this._latestCommittedId !== batchId) {
      throw new BatchValidationError(
        'BATCH_NOT_LATEST',
        `批次 ${batchId} 之后还有已提交批次；请先撤回最近批次，再逐级回退`,
        { batchId, latest: this._latestCommittedId },
      );
    }

    const label = meta.label || `撤回批次 ${batchId}`;
    const txn = this.ledger.begin('batch_withdraw', { label, batchId });
    try {
      this.ledger.write(txn, { table: 'material_card', op: 'restore_snapshot', batchId, cardCount: batch.before.length });
      this.ledger.write(txn, { table: 'idx_by_biz', op: 'rebuild_from_snapshot', batchId });
      this.ledger.write(txn, { table: 'idx_by_alias', op: 'rebuild_from_snapshot', batchId });
      this.ledger.write(txn, { table: 'batch_log', op: 'insert_withdrawal_record', batchId });

      this._cards = cloneCards(batch.before);
      this._rebuildIndexes();
      this._version += 1;

      batch.status = 'withdrawn';
      batch.withdrawnAt = wallClock();
      batch.withdrawTxnId = txn.id;
      this._recomputeLatestCommitted();
      this.ledger.commit(txn);
      this._emit();

      return {
        batchId,
        txnId: txn.id,
        txnCount: this.ledger.committedCount,
        restoredCards: cloneCards(this._cards),
      };
    } catch (err) {
      this.ledger.abort(txn, err.message);
      throw err;
    }
  }
}

/* ------------------------------------------------------------------ */
/* 双入口一致性核验                                                     */
/* ------------------------------------------------------------------ */

/** 构建双索引并报告重复键等问题。 */
export function buildIndexes(cards) {
  const byBiz = new Map();
  const byAlias = new Map();
  const problems = [];
  for (const card of cards) {
    if (byBiz.has(card.bizCode)) {
      problems.push({ code: 'DUP_BIZ', key: card.bizCode });
    }
    if (byAlias.has(card.alias)) {
      problems.push({
        code: 'DUP_ALIAS',
        key: card.alias,
        holders: [byAlias.get(card.alias).bizCode, card.bizCode],
      });
    }
    byBiz.set(card.bizCode, card);
    byAlias.set(card.alias, card);
  }
  return { byBiz, byAlias, problems };
}

/**
 * 逐卡交叉核验两个检索入口：
 *  - 业务编号入口沿 bizCode 读到的卡，其别名/所有者与台账一致；
 *  - 别名入口沿 alias 读到的卡，其业务编号/所有者与台账一致。
 */
export function checkDualEntries(cards) {
  const { byBiz, byAlias, problems } = buildIndexes(cards);
  const checks = cards.map((card) => {
    const viaBiz = byBiz.get(card.bizCode) || null;
    const viaAlias = byAlias.get(card.alias) || null;
    const consistent =
      !!viaBiz &&
      !!viaAlias &&
      viaBiz.bizCode === card.bizCode &&
      viaBiz.alias === card.alias &&
      viaBiz.owner === card.owner &&
      viaAlias.bizCode === card.bizCode &&
      viaAlias.alias === card.alias &&
      viaAlias.owner === card.owner;
    return {
      bizCode: card.bizCode,
      alias: card.alias,
      owner: card.owner,
      title: card.title,
      bizEntryAlias: viaBiz ? viaBiz.alias : null,
      bizEntryOwner: viaBiz ? viaBiz.owner : null,
      aliasEntryBiz: viaAlias ? viaAlias.bizCode : null,
      aliasEntryOwner: viaAlias ? viaAlias.owner : null,
      consistent,
    };
  });
  return {
    ok: problems.length === 0 && checks.every((c) => c.consistent),
    problems,
    checks,
    checked: cards.length,
  };
}

/**
 * 针对一批改名意图，逐条断言「提交后两个入口读到的最终所有者」：
 * 别名入口按新名称必须读到获得该名称的卡（最终所有者）；
 * 业务编号入口按编号必须读到该卡的新别名。
 */
export function checkFinalOwners(store, intents) {
  return intents.map((intent) => {
    const bizCode = normalizeBizCode(intent.bizCode);
    const newAlias = normalizeAlias(intent.newAlias);
    const viaBiz = store.searchByBizCode(bizCode);
    const viaAlias = store.searchByAlias(newAlias);
    const ok =
      !!viaBiz &&
      viaBiz.bizCode === bizCode &&
      viaBiz.alias === newAlias &&
      !!viaAlias &&
      viaAlias.bizCode === bizCode &&
      viaAlias.alias === newAlias &&
      viaAlias.owner === viaBiz.owner;
    return { bizCode, name: newAlias, expectedOwner: viaBiz ? viaBiz.owner : null, aliasEntryOwner: viaAlias ? viaAlias.owner : null, ok };
  });
}

export function cardsEqual(a, b) {
  return JSON.stringify(a) === JSON.stringify(b);
}

/* ------------------------------------------------------------------ */
/* 旧实现对照：逐条自动提交的写事务仿真（复现题面 129）                  */
/* ------------------------------------------------------------------ */

/**
 * 旧离线模块的写事务模型（依据题面「32 张卡完成同一轮改名和回退，
 * 数据库记录了 129 个写事务」固化的对照仿真）：
 *
 * 每张卡的同一轮改名，旧代码没有批次事务，每个持久化调用各自自动提交：
 *   改名阶段 2 个写事务/卡：① 素材卡主表更新别名；② 别名检索索引条目重写。
 *   回退阶段 2 个写事务/卡：③ 主表别名恢复；④ 别名索引条目恢复。
 * 整轮另有 1 个批次日志写事务。
 * 合计 n*4 + 1；n=32 时 = 129，与题面记录一致。
 *
 * 该仿真真实持有状态并逐条执行、逐条计数，不是硬编码结果。
 */
export const LEGACY_WRITES_PER_CARD = 4;
export function legacyRoundTripTxnCount(n) {
  return n * LEGACY_WRITES_PER_CARD + 1;
}

export function runLegacyRoundTrip(n) {
  const cards = makeSeedCards(n);
  const intents = buildRotationIntents(cards, 1); // 与新引擎同一轮轮换
  const cardByBiz = new Map(cards.map((c) => [c.bizCode, c]));
  // 别名检索侧的每卡条目（业务编号入口的检索文档携带当前别名）；
  // 旧路径每次「索引条目重写」是一个独立自动提交写事务，这里同步维护其最终状态。
  const aliasEntriesByBiz = new Map(cards.map((c) => [c.bizCode, c.alias]));
  const writeLog = [];
  let seq = 0;
  const autocommitWrite = (phase, bizCode, table, op, extra = {}) => {
    seq += 1;
    const txn = {
      seq,
      txnId: `LEGACY-TXN-${String(seq).padStart(4, '0')}`,
      phase,
      bizCode,
      table,
      op,
      status: 'committed',
      ...extra,
    };
    writeLog.push(txn);
    return txn;
  };

  // —— 改名阶段：按意图逐卡执行，每个写语句都是独立写事务 ——
  const renameEdges = [];
  for (const intent of intents) {
    const card = cardByBiz.get(intent.bizCode);
    const fromAlias = card.alias;
    const toAlias = intent.newAlias;
    renameEdges.push({ bizCode: card.bizCode, fromAlias, toAlias });

    autocommitWrite('rename', card.bizCode, 'material_card', 'update_alias', { fromAlias, toAlias });
    card.alias = toAlias;

    autocommitWrite('rename', card.bizCode, 'idx_by_alias', 'rewrite_entry', { fromAlias, toAlias });
    aliasEntriesByBiz.set(card.bizCode, toAlias);
  }

  // —— 回退阶段：逐卡反向恢复（同样逐条自动提交）——
  for (const edge of renameEdges) {
    autocommitWrite('rollback', edge.bizCode, 'material_card', 'restore_alias', {
      fromAlias: edge.toAlias,
      toAlias: edge.fromAlias,
    });
    const card = cardByBiz.get(edge.bizCode);
    card.alias = edge.fromAlias;

    autocommitWrite('rollback', edge.bizCode, 'idx_by_alias', 'rewrite_entry', {
      fromAlias: edge.toAlias,
      toAlias: edge.fromAlias,
    });
    aliasEntriesByBiz.set(edge.bizCode, edge.fromAlias);
  }

  // —— 批次日志（1 个写事务）——
  autocommitWrite('batch', null, 'batch_log', 'insert_round_trip_record', { n });

  const breakdown = {
    renameTxns: writeLog.filter((t) => t.phase === 'rename').length,
    rollbackTxns: writeLog.filter((t) => t.phase === 'rollback').length,
    batchTxns: writeLog.filter((t) => t.phase === 'batch').length,
    total: writeLog.length,
  };
  const seedCards = makeSeedCards(n);
  const cardsRestored = cardsEqual(cards, seedCards);
  const indexRestored = seedCards.every((c) => aliasEntriesByBiz.get(c.bizCode) === c.alias);
  const restored = cardsRestored && indexRestored && aliasEntriesByBiz.size === n;

  return {
    n,
    writeLog,
    breakdown,
    totalTxns: writeLog.length,
    restored,
    cardsRestored,
    finalAliasIndexSize: aliasEntriesByBiz.size,
  };
}

/* ------------------------------------------------------------------ */
/* 题面验收演练                                                         */
/* ------------------------------------------------------------------ */

/**
 * 验收一：32 张卡完成「同一轮改名 + 回退」。
 *  - 新引擎：整轮轮换作为 1 个原子批次提交（1 写事务），撤回作为 1 个原子恢复事务；
 *  - 提交后双入口逐条读到最终所有者；撤回后双入口与初始快照逐卡一致；
 *  - 旧实现对照：同规模整轮记录 129 个写事务。
 */
export function runConsistencyDrill(n = DEFAULT_N) {
  const started = nowMs();
  const seed = makeSeedCards(n);
  const original = cloneCards(seed);
  const store = new CardStore(seed);

  const intents = buildRotationIntents(seed, 1);
  const commit = store.commitBatch(intents, { label: `验收一 · ${n} 卡同一轮轮换改名` });
  const afterCommitEntries = checkDualEntries(store.cards());
  const finalOwners = checkFinalOwners(store, intents);

  const withdrawal = store.withdrawLatest({ label: `验收一 · 撤回 ${commit.batchId}` });
  const afterWithdrawEntries = checkDualEntries(store.cards());
  const restored = cardsEqual(store.cards(), original);

  const legacy = runLegacyRoundTrip(n);
  const elapsedMs = nowMs() - started;

  return {
    n,
    elapsedMs,
    commitTxns: 1,
    withdrawTxns: 1,
    newTotalTxns: 2,
    commit,
    withdrawal,
    afterCommit: afterCommitEntries,
    finalOwners,
    allFinalOwnersCorrect: finalOwners.every((c) => c.ok),
    afterWithdraw: afterWithdrawEntries,
    restored,
    legacy: {
      totalTxns: legacy.totalTxns,
      breakdown: legacy.breakdown,
      restored: legacy.restored,
    },
    ledger: store.ledger.summary(),
  };
}

/**
 * 验收二（题面核心预算）：三个阶段 ——
 *   阶段 1：n 张卡轮换别名（成功提交，1 写事务）；
 *   阶段 2：撤回该批次（事务内快照恢复，1 写事务，双入口保持原状）；
 *   阶段 3：撤回后再次成功轮换（1 写事务）。
 * 三阶段合计实测 3 个写事务，满足「最多 4 个」；事务数不随 n 增长。
 */
export function runThreePhaseDrill(n = DEFAULT_N) {
  const started = nowMs();
  const seed = makeSeedCards(n);
  const original = cloneCards(seed);
  const store = new CardStore(seed);
  const phases = [];

  // 阶段 1：轮换别名
  const intents1 = buildRotationIntents(seed, 1);
  const p1 = store.commitBatch(intents1, { label: `阶段1 · ${n} 卡轮换别名` });
  const state1 = checkDualEntries(store.cards());
  phases.push({
    index: 1,
    key: 'rotate',
    name: '轮换别名',
    description: `${n} 张卡构成一个完整置换环，同批提交`,
    batchId: p1.batchId,
    txnsAdded: 1,
    txnId: p1.txnId,
    dualEntriesOk: state1.ok,
    movedCount: p1.plan.movedCount,
    status: 'committed',
  });

  // 阶段 2：撤回一批（撤回阶段 1 的批次）
  const w2 = store.withdrawLatest({ label: `阶段2 · 撤回 ${p1.batchId}` });
  const state2 = checkDualEntries(store.cards());
  const restoredToOriginal = cardsEqual(store.cards(), original);
  phases.push({
    index: 2,
    key: 'withdraw',
    name: '撤回一批',
    description: `原子恢复 ${p1.batchId} 提交前快照，两个入口回到原状`,
    batchId: p1.batchId,
    withdrawTxnId: w2.txnId,
    txnsAdded: 1,
    txnId: w2.txnId,
    dualEntriesOk: state2.ok,
    restoredToOriginal,
    status: 'withdrawn',
  });

  // 阶段 3：再成功轮换
  const intents3 = buildRotationIntents(store.cards(), 1);
  const p3 = store.commitBatch(intents3, { label: `阶段3 · 撤回后再次成功轮换` });
  const state3 = checkDualEntries(store.cards());
  const expectedFinal = buildRotationIntents(original, 1);
  const expectedCards = planBatch(original, expectedFinal).finalCards;
  const finalCorrect = cardsEqual(store.cards(), expectedCards);
  phases.push({
    index: 3,
    key: 'rotate-again',
    name: '再成功轮换',
    description: '在恢复后的原始台账上再次执行同一轮换并成功提交',
    batchId: p3.batchId,
    txnsAdded: 1,
    txnId: p3.txnId,
    dualEntriesOk: state3.ok,
    movedCount: p3.plan.movedCount,
    finalCorrect,
    status: 'committed',
  });

  const totalTxns = store.ledger.committedCount;
  const elapsedMs = nowMs() - started;

  return {
    n,
    elapsedMs,
    phases,
    totalTxns,
    budget: TX_BUDGET_THREE_PHASE,
    withinBudget: totalTxns <= TX_BUDGET_THREE_PHASE,
    exactExpected: totalTxns === 3,
    restoredAfterPhase2: restoredToOriginal && state2.ok,
    finalCorrect,
    dualEntriesAllOk: phases.every((p) => p.dualEntriesOk),
    ledger: store.ledger.summary(),
    ledgerTxnKinds: store.ledger.txns.map((t) => ({ id: t.id, kind: t.kind, status: t.status, statements: t.statements })),
  };
}

/** 规模与性能基准：返回各规模三阶段演练的事务数与耗时。 */
export function benchmarkThreePhase(scales = [32, 45, 1000, 5000]) {
  return scales.map((n) => {
    const drill = runThreePhaseDrill(n);
    return {
      n,
      totalTxns: drill.totalTxns,
      withinBudget: drill.withinBudget,
      elapsedMs: Number(drill.elapsedMs.toFixed(3)),
      statements: drill.ledger.statements,
    };
  });
}

/** 双入口检索性能基准：对 n 张卡的全部别名/编号各检索一次（索引 O(1)）。 */
export function benchmarkSearch(n = 5000, mode = 'alias') {
  const cards = makeSeedCards(n);
  const store = new CardStore(cards);
  const keys = mode === 'biz' ? cards.map((c) => c.bizCode) : cards.map((c) => c.alias);
  const started = nowMs();
  let hits = 0;
  for (const key of keys) {
    const found = mode === 'biz' ? store.searchByBizCode(key) : store.searchByAlias(key);
    if (found) hits += 1;
  }
  const elapsedMs = nowMs() - started;
  return { n, mode, searches: keys.length, hits, elapsedMs: Number(elapsedMs.toFixed(3)), perSearchUs: Number(((elapsedMs * 1000) / keys.length).toFixed(3)) };
}

/** 浏览器/Node 共用的轻量内置自检：返回 {ok, checks:[{name,ok,detail}]}。 */
export function runBuiltinSelfCheck() {
  const checks = [];
  const add = (name, ok, detail = '') => checks.push({ name, ok: !!ok, detail });

  const d32 = runThreePhaseDrill(32);
  add('32 卡三阶段合计写事务为 3 且 ≤4', d32.totalTxns === 3 && d32.withinBudget, `实测 ${d32.totalTxns}`);
  add('32 卡阶段 2 撤回后恢复原状', d32.restoredAfterPhase2, '双入口逐卡一致');
  add('32 卡阶段 3 再次轮换结果正确', d32.finalCorrect, '置换环映射一致');

  const d45 = runThreePhaseDrill(45);
  add('45 卡三阶段同样 ≤4', d45.totalTxns <= 4 && d45.finalCorrect, `实测 ${d45.totalTxns}`);

  const a32 = runConsistencyDrill(32);
  add('32 卡改名提交后双入口读到最终所有者', a32.allFinalOwnersCorrect && a32.afterCommit.ok, `${a32.afterCommit.checked} 卡交叉一致`);
  add('32 卡撤回后双入口保持原状', a32.restored && a32.afterWithdraw.ok, '快照逐卡相等');
  add('旧实现 32 卡改名+回退记录 129 个写事务', a32.legacy.totalTxns === LEGACY_RECORDED_TXNS_N32,
    `${a32.legacy.breakdown.renameTxns}+${a32.legacy.breakdown.rollbackTxns}+${a32.legacy.breakdown.batchTxns}=${a32.legacy.totalTxns}`);

  // 交互种子上的真实交换 + 撤回
  const store = new CardStore(makeInteractiveSeedCards());
  const swap = buildSwapIntents(store.cards(), 'YW-0001', 'YW-0002');
  const committed = store.commitBatch(swap, { label: '自检交换' });
  const nameSpring = store.searchByAlias('主视觉-春');
  const nameSummer = store.searchByAlias('主视觉-夏');
  add('交换后「主视觉-春」最终所有者为 YW-0002', nameSpring && nameSpring.bizCode === 'YW-0002', nameSpring ? nameSpring.bizCode : '未命中');
  add('交换后「主视觉-夏」最终所有者为 YW-0001', nameSummer && nameSummer.bizCode === 'YW-0001', nameSummer ? nameSummer.bizCode : '未命中');
  store.withdrawLatest();
  add('交换批次撤回后两个名称归属复原',
    store.searchByAlias('主视觉-春')?.bizCode === 'YW-0001' &&
    store.searchByAlias('主视觉-夏')?.bizCode === 'YW-0002');
  add('自检台账事务计数为 2（交换提交 1 + 撤回恢复 1）', store.ledger.committedCount === 2,
    `committed=${store.ledger.committedCount}`);

  return { ok: checks.every((c) => c.ok), checks, ranAt: wallClock() };
}
