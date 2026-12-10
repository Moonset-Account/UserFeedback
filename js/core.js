/**
 * fsync/1 —— 校屏双页标记汇合的纯前端同步内核（无 DOM、无网络、无依赖）
 *
 * 对应题面场景（公开样例）：
 *   接收者（校屏副页）持有版本 7；主窗在同一轮编辑中把若干标记改了又改回，
 *   合并后当前版本为 9，相对 v7 最终只有 0、1、2 号三处差异；
 *   慢副页可能先收到合并净差 v9，旧帧 v8 随后才迟到。
 *   约束：画面版本只能前进；旧版本里存在、新版已清除的标记不得复活；
 *   追赶这一轮的 UTF-8 JSON 正文累计 <= 120 字节，重送相同版本同样计费。
 *
 * 双方约定的线上格式（紧凑、键名最短、UTF-8）：
 *   追赶请求  {"r":7}
 *     r: 接收方当前持有的最高版本号
 *   数据帧    {"v":9,"b":7,"u":[[i,rev,text], ...]}
 *     v:   本帧版本号（单调递增的提交水位）
 *     b:   本帧“净差”所基于的基线版本（本轮副页持有 b=7 的完整快照）
 *     u:   相对基线 b 的全部净变化元组：
 *            [序号 i, 写入版本 rev, 文字 text]   —— 存活标记
 *            [序号 i, 写入版本 rev, null]        —— 删除墓碑（新版已清掉）
 *
 * 正确性由两层规则共同保证：
 *   1. 帧水位门控：v <= 接收方 highV 的帧一律判为 stale/duplicate，不改动画面
 *      （因此 9 之后迟到的 8 不可能让画面倒退，也不可能回放旧标记）。
 *   2. 合并净差按基线重建：v9 是相对 v7 的完整净差；应用时从保留的 v7 基线
 *      重建后再套用 u 与墓碑，因此即使按 7→8→9 的正常顺序汇合，v8 中
 *      “改了又改回”的临时标记也会被 v9 的净差结果正确覆盖。
 *
 * 字节计量一律使用 TextEncoder 的 UTF-8 字节数；每次发送（含同版本重发）
 * 都经 WireMeter.recordSend 计费。
 */

export const PROTOCOL = 'fsync/1';

/** 题面约定的追赶轮正文累积上限（字节）。 */
export const ROUND_BUDGET_BYTES = 120;

/** 本轮标记枚数范围（题面：17 至 37 枚）。 */
export const MIN_MARKER_COUNT = 17;
export const MAX_MARKER_COUNT = 37;
export const CANONICAL_N = 37;

/** 题面版本链。 */
export const SEED_VERSION = 7;
export const LATE_VERSION = 8;
export const MERGED_VERSION = 9;

/** 相对 v7 的最终差异恰为 0、1、2 号。 */
export const CHANGED_IDS = [0, 1, 2];
/** v8 中被临时改动、在合并到 v9 时改回的标记（用于演示合并 coalesce）。 */
export const TRANSIENT_IDS = [3, 4, 5];

/* ------------------------------------------------------------------ */
/* 字节与编码                                                          */
/* ------------------------------------------------------------------ */

/** 字符串的 UTF-8 字节数（注意：中文每字 3 字节，不能按字符数计费）。 */
export function utf8ByteLength(text) {
  return new TextEncoder().encode(String(text)).length;
}

/** 一帧 JSON 正文的 UTF-8 字节数（JSON.stringify 默认无多余空白）。 */
export function frameByteLength(frame) {
  return utf8ByteLength(JSON.stringify(frame));
}

/** 预算判定（含边界：恰好等于上限视为通过）。 */
export function checkBudget(usedBytes, limitBytes = ROUND_BUDGET_BYTES) {
  const used = Number(usedBytes);
  const limit = Number(limitBytes);
  return {
    ok: Number.isFinite(used) && used <= limit,
    used,
    limit,
    remaining: Math.max(0, limit - used),
  };
}

/* ------------------------------------------------------------------ */
/* 合成夹具（全部为本地确定性合成输入，不含任何真实数据）                */
/* ------------------------------------------------------------------ */

export function baseMarkerText(i) {
  return `底${i}`;
}

export function finalMarkerText(i) {
  return `新${i}`;
}

export function transientMarkerText(i) {
  // v8 是已被合并丢弃的中间帧，临时值用最短合成码（2 字节 ASCII），
  // 使题面这一轮“所有在途正文合计”也能压在 120 字节内。
  return `t${i}`;
}

export function staleMarkerText(i) {
  return `旧${i}`;
}

/** 生成副页在版本 7 持有的 N 枚标记（序号即数组下标 0..N-1）。 */
export function createSeedMarkers(n) {
  if (!Number.isInteger(n) || n < 1) {
    throw new RangeError(`marker count must be a positive integer, got ${n}`);
  }
  return Array.from({ length: n }, (_, i) => ({
    no: i,
    text: baseMarkerText(i),
    alive: true,
    rev: SEED_VERSION,
  }));
}

/** 主窗合并到 v9 后的期望终态：仅 0/1/2 取新值，其余与 v7 完全一致。 */
export function expectedFinalMarkers(n) {
  const markers = createSeedMarkers(n);
  for (const i of CHANGED_IDS) {
    markers[i] = { no: i, text: finalMarkerText(i), alive: true, rev: MERGED_VERSION };
  }
  return markers;
}

/* ------------------------------------------------------------------ */
/* 约定报文                                                            */
/* ------------------------------------------------------------------ */

/** 副页发起的追赶请求：我持有版本 fromVersion。 */
export function createCatchupRequest(fromVersion = SEED_VERSION) {
  return { r: fromVersion };
}

/**
 * 旧帧 v8：主窗在合并过程中产生的中间帧，临时改动 3/4/5 号。
 * 该帧在慢链路上迟到，题面要求它在 v9 之后才到达副页。
 */
export function createV8Frame() {
  return {
    v: LATE_VERSION,
    b: SEED_VERSION,
    u: TRANSIENT_IDS.map((i) => [i, LATE_VERSION, transientMarkerText(i)]),
  };
}

/**
 * 合并净差 v9（追赶报文）：主窗把同一轮的“改了又改回”全部合并后，
 * 相对副页基线 v7 的净变化只有 0、1、2 三处。
 */
export function createV9CatchupFrame() {
  return {
    v: MERGED_VERSION,
    b: SEED_VERSION,
    u: CHANGED_IDS.map((i) => [i, MERGED_VERSION, finalMarkerText(i)]),
  };
}

/** 边界场景专用：v9 净差中删除 10 号标记（墓碑，text=null）。 */
export function createDeletionV9Frame() {
  return {
    v: MERGED_VERSION,
    b: SEED_VERSION,
    u: [
      ...CHANGED_IDS.map((i) => [i, MERGED_VERSION, finalMarkerText(i)]),
      [10, MERGED_VERSION, null],
    ],
  };
}

/** 边界场景专用：旧帧 v8 中 10 号仍存活、带旧文字。 */
export function createDeletionV8Frame() {
  return {
    v: LATE_VERSION,
    b: SEED_VERSION,
    u: [[10, LATE_VERSION, staleMarkerText(10)]],
  };
}

/* ------------------------------------------------------------------ */
/* 状态比较                                                            */
/* ------------------------------------------------------------------ */

export function cloneMarkers(markers) {
  return markers.map((m) => ({ ...m }));
}

/** 两份标记表的序号/文字/存活/版本戳是否逐项一致。 */
export function markersEqual(a, b) {
  if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return false;
  return a.every((m, i) => {
    const n = b[i];
    return !!n
      && m.no === n.no
      && m.text === n.text
      && m.alive === n.alive
      && m.rev === n.rev;
  });
}

/** 相对种子基线发生变化的序号列表（比较完整记录）。 */
export function diffIdsVsSeed(current, seed) {
  const ids = [];
  const len = Math.min(current.length, seed.length);
  for (let i = 0; i < len; i += 1) {
    const a = current[i];
    const b = seed[i];
    if (a.text !== b.text || a.alive !== b.alive || a.rev !== b.rev) ids.push(i);
  }
  return ids;
}

/* ------------------------------------------------------------------ */
/* 报文校验                                                            */
/* ------------------------------------------------------------------ */

export function validateFrame(frame, markerCount) {
  if (typeof frame !== 'object' || frame === null || Array.isArray(frame)) {
    return { ok: false, error: 'FRAME_NOT_OBJECT' };
  }
  const { v, b, u } = frame;
  if (!Number.isInteger(v) || v < 1) return { ok: false, error: 'BAD_VERSION_V' };
  if (!Number.isInteger(b) || b < 1) return { ok: false, error: 'BAD_BASE_B' };
  if (!Array.isArray(u)) return { ok: false, error: 'BAD_UPDATES_U' };
  for (const tuple of u) {
    if (!Array.isArray(tuple) || tuple.length !== 3) {
      return { ok: false, error: 'BAD_TUPLE_SHAPE' };
    }
    const [id, rev, text] = tuple;
    if (!Number.isInteger(id) || id < 0 || id >= markerCount) {
      return { ok: false, error: `MARKER_ID_OUT_OF_RANGE:${String(id)}` };
    }
    if (!Number.isInteger(rev) || rev < 1) return { ok: false, error: 'BAD_REV' };
    if (text !== null && typeof text !== 'string') return { ok: false, error: 'BAD_TEXT' };
  }
  return { ok: true };
}

/* ------------------------------------------------------------------ */
/* 接收方：单调水位 + 基线净差重建 + 墓碑                               */
/* ------------------------------------------------------------------ */

export class Receiver {
  /**
   * @param {Array} seedMarkers 接收方在 seedVersion 持有的完整快照
   * @param {number} seedVersion
   */
  constructor(seedMarkers, seedVersion = SEED_VERSION) {
    if (!Array.isArray(seedMarkers) || seedMarkers.length === 0) {
      throw new Error('Receiver requires a non-empty seed marker snapshot');
    }
    this.n = seedMarkers.length;
    this.seedVersion = seedVersion;
    this.highV = seedVersion;
    /** 保留各基线版本的完整快照，供净差帧按 b 重建。 */
    this.bases = new Map([[seedVersion, cloneMarkers(seedMarkers)]]);
    this.markers = cloneMarkers(seedMarkers);
    /** 应用结果历史（测试与界面日志使用）。 */
    this.history = [];
  }

  /**
   * 应用一帧到达报文。纯状态变更；不负责传输与计时。
   * 返回 { ok, outcome, ... }：
   *   outcome = applied | stale | duplicate | invalid | base-missing
   */
  apply(frame) {
    const validation = validateFrame(frame, this.n);
    if (!validation.ok) {
      const entry = { outcome: 'invalid', v: frame?.v ?? null, error: validation.error };
      this.history.push(entry);
      return { ok: false, outcome: 'invalid', error: validation.error, changed: [] };
    }

    const { v } = frame;

    // 规则 1：画面版本只能前进。同版本重发按重复处理；更旧的迟到帧丢弃。
    if (v <= this.highV) {
      const outcome = v === this.highV ? 'duplicate' : 'stale';
      const entry = { outcome, v, highV: this.highV };
      this.history.push(entry);
      return {
        ok: true,
        outcome,
        v,
        highV: this.highV,
        changed: [],
        reason: outcome === 'duplicate'
          ? 'same-version-resend-ignored'
          : `older-frame-${v}-after-high-water-${this.highV}`,
      };
    }

    // 规则 2：净差帧必须基于本端保留的基线；按基线重建后套用全部元组。
    const base = this.bases.get(frame.b);
    if (!base) {
      const error = `BASE_NOT_HELD:b=${frame.b}`;
      this.history.push({ outcome: 'base-missing', v, b: frame.b, error });
      return { ok: false, outcome: 'base-missing', error, changed: [] };
    }

    const next = cloneMarkers(base);
    const changed = [];
    for (const [id, rev, text] of frame.u) {
      const before = next[id] ? { ...next[id] } : null;
      const record = text === null
        ? { no: id, text: before ? before.text : '', alive: false, rev }
        : { no: id, text, alive: true, rev };
      next[id] = record;
      changed.push({ id, before, after: { ...record } });
    }

    this.markers = next;
    this.highV = v;
    this.bases.set(v, cloneMarkers(next));
    this.history.push({ outcome: 'applied', v, b: frame.b, changedIds: changed.map((c) => c.id) });

    return { ok: true, outcome: 'applied', v, b: frame.b, changed };
  }

  snapshot() {
    return cloneMarkers(this.markers);
  }

  get(id) {
    return this.markers[id];
  }
}

/* ------------------------------------------------------------------ */
/* 字节计量：每次发送都计费，重送相同版本也不例外                        */
/* ------------------------------------------------------------------ */

export class WireMeter {
  constructor() {
    this.reset();
  }

  reset() {
    /** @type {Array<{seq:number, phase:string, label:string, v:number|null, bytes:number}>} */
    this.records = [];
    this.totalBytes = 0;
    /** 追赶轮口径：追赶请求 + 合并净差 + 任何追赶重发。 */
    this.catchupBytes = 0;
    this.phaseBytes = Object.create(null);
  }

  /**
   * 记录一次正文发送。
   * @param {{frame:object, phase?:'request'|'catchup-delta'|'frame'|'retransmit', label?:string}} entry
   */
  recordSend({ frame, phase = 'frame', label = '' }) {
    const bytes = frameByteLength(frame);
    const rec = {
      seq: this.records.length + 1,
      phase,
      label,
      v: typeof frame?.v === 'number' ? frame.v : (typeof frame?.r === 'number' ? frame.r : null),
      bytes,
    };
    this.records.push(rec);
    this.totalBytes += bytes;
    this.phaseBytes[phase] = (this.phaseBytes[phase] || 0) + bytes;
    if (phase === 'request' || phase === 'catchup-delta' || phase === 'retransmit') {
      this.catchupBytes += bytes;
    }
    return rec;
  }
}

/* ------------------------------------------------------------------ */
/* 确定性脚本化轮次（Node 核验 / 测试共用；浏览器界面另有带时序的播放）    */
/* ------------------------------------------------------------------ */

/**
 * 题面样例轮（交付顺序：v9 先到，旧 v8 后到）。
 * 发送时间线（与界面播放一致）：
 *   t0 主窗提交 v8，旧帧进入慢链路排队（发送即计费）
 *   t1 主窗合并到 v9
 *   t2 副页发追赶请求 {"r":7}（计费）
 *   t3 主窗回合并净差 v9（追赶报文，计费），副页立即应用
 *   t4 迟到的 v8 送达，被水位门控丢弃
 */
export function runCanonicalScenario({ n = CANONICAL_N, meter = new WireMeter() } = {}) {
  const seed = createSeedMarkers(n);
  const receiver = new Receiver(seed, SEED_VERSION);
  const v8 = createV8Frame();
  const request = createCatchupRequest(SEED_VERSION);
  const v9 = createV9CatchupFrame();

  meter.recordSend({ frame: v8, phase: 'frame', label: '旧帧 v8 进入慢链路（延迟投递）' });
  meter.recordSend({ frame: request, phase: 'request', label: '副页追赶请求 {"r":7}' });
  meter.recordSend({ frame: v9, phase: 'catchup-delta', label: '合并净差 v9（仅 0/1/2）' });

  const resultV9 = receiver.apply(v9);
  const resultV8Late = receiver.apply(v8);

  const expected = expectedFinalMarkers(n);
  const diffIds = diffIdsVsSeed(receiver.markers, seed);

  return {
    kind: 'canonical-reorder',
    n,
    seed,
    meter,
    frames: { v8, request, v9 },
    receiver,
    resultV9,
    resultV8Late,
    expected,
    diffIds,
    finalMatch: markersEqual(receiver.markers, expected),
    highV: receiver.highV,
    catchupBytes: meter.catchupBytes,
    totalBytes: meter.totalBytes,
    budget: checkBudget(meter.catchupBytes),
  };
}

/** 正常链路：v7 → v8 → v9 按帧有序汇合，终态必须与样例 v9 完全一致。 */
export function runOrderedScenario({ n = CANONICAL_N, meter = new WireMeter() } = {}) {
  const seed = createSeedMarkers(n);
  const receiver = new Receiver(seed, SEED_VERSION);
  const v8 = createV8Frame();
  const v9 = createV9CatchupFrame();

  meter.recordSend({ frame: v8, phase: 'frame', label: 'v8 按帧送达' });
  const resultV8 = receiver.apply(v8);
  meter.recordSend({ frame: v9, phase: 'frame', label: 'v9 合并净差按帧送达' });
  const resultV9 = receiver.apply(v9);

  const expected = expectedFinalMarkers(n);
  return {
    kind: 'ordered',
    n,
    seed,
    meter,
    frames: { v8, v9 },
    receiver,
    resultV8,
    resultV9,
    expected,
    diffIds: diffIdsVsSeed(receiver.markers, seed),
    finalMatch: markersEqual(receiver.markers, expected),
    highV: receiver.highV,
  };
}

/** 边界：相同 v9 重送一次——发送照常计费，接收方幂等忽略。 */
export function runDuplicateScenario({ n = CANONICAL_N } = {}) {
  const canonical = runCanonicalScenario({ n });
  const { meter, frames, receiver } = canonical;
  const before = receiver.snapshot();
  const retransmitRec = meter.recordSend({
    frame: frames.v9,
    phase: 'retransmit',
    label: '相同版本 v9 重送（同样计费）',
  });
  const duplicateResult = receiver.apply(frames.v9);
  const after = receiver.snapshot();
  return {
    ...canonical,
    kind: 'duplicate',
    retransmitBytes: retransmitRec.bytes,
    duplicateResult,
    stateUnchanged: markersEqual(before, after),
    catchupBytesAfter: meter.catchupBytes,
    totalBytesAfter: meter.totalBytes,
  };
}

/**
 * 边界：新版删除标记（墓碑），旧 v8 仍带该标记的旧文字。
 * order='reorder'：v9（含墓碑）先到、v8 迟到（题面顺序）。
 * order='ordered'：v8 先到、v9 墓碑后到（正常顺序）。
 */
export function runDeletionScenario({ n = CANONICAL_N, order = 'reorder' } = {}) {
  const seed = createSeedMarkers(n);
  const receiver = new Receiver(seed, SEED_VERSION);
  const v8 = createDeletionV8Frame();
  const v9 = createDeletionV9Frame();

  let first;
  let second;
  if (order === 'ordered') {
    first = receiver.apply(v8);
    second = receiver.apply(v9);
  } else {
    first = receiver.apply(v9);
    second = receiver.apply(v8);
  }

  const marker10 = receiver.get(10);
  return {
    kind: `deletion-${order}`,
    n,
    order,
    receiver,
    frames: { v8, v9 },
    first,
    second,
    marker10,
    deletedStaysDeleted: marker10 && marker10.alive === false,
    oldTextNotResurrected: marker10 && marker10.text !== staleMarkerText(10),
    highV: receiver.highV,
  };
}

/** 性能小测：重复跑完整样例轮，返回真实耗时与吞吐。 */
export function measureCanonicalThroughput(rounds = 500) {
  const t0 = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
  let checksum = 0;
  for (let i = 0; i < rounds; i += 1) {
    const r = runCanonicalScenario();
    checksum += r.finalMatch ? 1 : 0;
  }
  const t1 = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
  const totalMs = t1 - t0;
  return {
    rounds,
    matchedRounds: checksum,
    totalMs: Number(totalMs.toFixed(3)),
    avgMs: Number((totalMs / rounds).toFixed(4)),
    roundsPerSecond: Math.round((rounds / totalMs) * 1000),
  };
}
