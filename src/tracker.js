// 严格连续序号 + 代际换号隔离的接收核心（同构模块，无 DOM 依赖）。
//
// 接收规则（与题面逐条对应）：
//  1. 帧必须是 16 字节的整数倍，且每条记录 CRC-16 正确，否则整帧/该条拒绝。
//  2. 页面只维护“当前代”一条活动序列：同代内只接受 seq === lastSeq + 1。
//     重复(seq===last)、回退(seq<last)、跳号(seq>last+1) 一律拒绝且不推进游标。
//  3. 出现未知 gen 且其首条 seq === 1 时，判定为设备重新编号：
//     封存旧代完整序列，开启新一代，当前序列切换为新一代（序号从 1 开始）。
//  4. 换号之后迟到的旧代帧（gen 已封存）一律按 stale-generation 拒绝，
//     旧一代的尾数在任何情况下都不会 append 进当前代序列。
//
// 本模块只做前端接收与状态管理，不包含任何网络或漏洞利用逻辑。

import { READING_SIZE, decodeReading } from './codec.js';

export const REJECT_REASON = Object.freeze({
  MALFORMED_LENGTH: 'malformed-length',
  CHECKSUM: 'checksum',
  BAD_START: 'bad-generation-start',
  STALE_GENERATION: 'stale-generation',
  DUPLICATE: 'duplicate',
  OUT_OF_ORDER: 'out-of-order',
  GAP: 'gap',
});

export const REASON_LABEL = Object.freeze({
  'malformed-length': '帧长度非法（不是 16 字节整数倍）',
  checksum: 'CRC-16 校验失败',
  'bad-generation-start': '新一代未从序号 1 重新编号',
  'stale-generation': '旧一代迟到尾数（代际已封存，禁止混入）',
  duplicate: '重复序号',
  'out-of-order': '序号回退 / 乱序',
  gap: '序号跳号（缺少中间读数）',
});

function cloneReading(rec) {
  return { gen: rec.gen, seq: rec.seq, tick: rec.tick, value: rec.value };
}

export class IngestTracker {
  constructor(options = {}) {
    this.startSeq = Number(options.startSeq) || 1;
    this.reset();
  }

  reset() {
    /** @type {Map<number, {gen:number,lastSeq:number,readings:Array,closed:boolean,openedAtUpdate:number|null}>} */
    this.lineages = new Map();
    this.order = [];
    this.currentGenId = null;
    this.accepted = 0;
    this.rejections = []; // 记录级拒绝明细
    this.frameRejections = []; // 帧级拒绝（如长度非法）
    this.switches = [];
    this._rejectSeq = 0;
  }

  get current() {
    return this.currentGenId == null ? null : this.lineages.get(this.currentGenId) || null;
  }

  get acceptedBytes() {
    return this.accepted * READING_SIZE;
  }

  /** 处理一条已解码记录；meta 可带 updateIndex / title / frameIndex。 */
  ingestRecord(rec, meta = {}) {
    const base = {
      id: (this._rejectSeq += 1),
      updateIndex: meta.updateIndex ?? null,
      offset: meta.offset ?? 0,
      gen: rec && Number.isFinite(rec.gen) ? rec.gen : null,
      seq: rec && Number.isFinite(rec.seq) ? rec.seq : null,
    };

    if (!rec || rec.ok === false) {
      return this._reject({ ...base, reason: REJECT_REASON.MALFORMED_LENGTH, detail: (rec && rec.error) || 'decode-failed' });
    }
    if (rec.crcOk === false) {
      return this._reject({ ...base, reason: REJECT_REASON.CHECKSUM, detail: `CRC ${rec.crcStored} ≠ ${rec.crcCalc}` });
    }

    const gen = rec.gen;
    const seq = rec.seq;
    const current = this.current;

    // 还没有任何活动代：第一条必须是重新编号后的起点 1。
    if (!current) {
      if (seq !== this.startSeq) {
        return this._reject({ ...base, reason: REJECT_REASON.BAD_START, detail: `首个序号应为 ${this.startSeq}，实际 ${seq}` });
      }
      this._openLineage(gen, meta.updateIndex ?? null);
      this._accept(rec);
      return { ok: true, accepted: true, opened: true, switched: false, record: cloneReading(rec) };
    }

    // 来自不同代际的记录。
    if (gen !== current.gen) {
      if (this.lineages.has(gen)) {
        // 已知旧代（已封存）的迟到尾数：绝不允许进入当前代。
        return this._reject({
          ...base,
          reason: REJECT_REASON.STALE_GENERATION,
          detail: `G${gen} 已封存；当前代为 G${current.gen}（末序号 ${current.lastSeq}）`,
        });
      }
      // 全新代际 => 半程设备重新编号；首条必须从 1 开始。
      if (seq !== this.startSeq) {
        return this._reject({
          ...base,
          reason: REJECT_REASON.BAD_START,
          detail: `新代 G${gen} 首条序号应为 ${this.startSeq}，实际 ${seq}`,
        });
      }
      current.closed = true; // 封存旧代完整序列
      const from = current.gen;
      this._openLineage(gen, meta.updateIndex ?? null);
      this.switches.push({ from, to: gen, atUpdate: meta.updateIndex ?? null });
      this._accept(rec);
      return { ok: true, accepted: true, opened: true, switched: true, from, to: gen, record: cloneReading(rec) };
    }

    // 同一代内：只接受上一序号之后的连续读数。
    const last = current.lastSeq;
    if (seq === last) {
      return this._reject({ ...base, reason: REJECT_REASON.DUPLICATE, detail: `序号 ${seq} 已存在（上一序号 ${last}）` });
    }
    if (seq < last) {
      return this._reject({ ...base, reason: REJECT_REASON.OUT_OF_ORDER, detail: `序号 ${seq} 早于上一序号 ${last}` });
    }
    if (seq > last + 1) {
      return this._reject({ ...base, reason: REJECT_REASON.GAP, detail: `缺少序号 ${last + 1}，实际收到 ${seq}` });
    }

    this._accept(rec);
    return { ok: true, accepted: true, opened: false, switched: false, record: cloneReading(rec) };
  }

  /**
   * 处理一个更新帧（可含多条 16 字节记录）。
   * 长度不是 16 整数倍时整帧拒绝且不改动状态。
   */
  ingestFrame(frame, meta = {}) {
    const bytes = frame instanceof Uint8Array ? frame : new Uint8Array(frame || []);
    if (bytes.length === 0 || bytes.length % READING_SIZE !== 0) {
      const rejection = {
        id: (this._rejectSeq += 1),
        updateIndex: meta.updateIndex ?? null,
        offset: -1,
        gen: null,
        seq: null,
        reason: REJECT_REASON.MALFORMED_LENGTH,
        detail: `帧长度 ${bytes.length} 字节，不是 ${READING_SIZE} 的整数倍`,
      };
      this.rejections.push(rejection);
      this.frameRejections.push(rejection);
      return { frameOk: false, acceptedCount: 0, results: [{ ok: false, accepted: false, rejection }] };
    }

    const results = [];
    let acceptedCount = 0;
    for (let offset = 0; offset < bytes.length; offset += READING_SIZE) {
      const decoded = decodeReading(bytes, offset);
      const result = this.ingestRecord(decoded, { ...meta, offset });
      results.push(result);
      if (result.accepted) acceptedCount += 1;
    }
    return { frameOk: true, acceptedCount, results };
  }

  /** 导出可序列化的界面状态快照。 */
  getState() {
    const lineages = this.order.map((gen) => {
      const lin = this.lineages.get(gen);
      return {
        gen: lin.gen,
        lastSeq: lin.lastSeq,
        closed: lin.closed,
        openedAtUpdate: lin.openedAtUpdate,
        readings: lin.readings.map((r) => ({ ...r })),
      };
    });
    return {
      currentGenId: this.currentGenId,
      current: this.current ? {
        gen: this.current.gen,
        lastSeq: this.current.lastSeq,
        closed: this.current.closed,
        openedAtUpdate: this.current.openedAtUpdate,
        readings: this.current.readings.map((r) => ({ ...r })),
      } : null,
      lineages,
      accepted: this.accepted,
      acceptedBytes: this.acceptedBytes,
      rejections: this.rejections.map((r) => ({ ...r })),
      switches: this.switches.map((s) => ({ ...s })),
    };
  }

  _openLineage(gen, updateIndex) {
    const lineage = { gen, lastSeq: 0, readings: [], closed: false, openedAtUpdate: updateIndex };
    this.lineages.set(gen, lineage);
    this.order.push(gen);
    this.currentGenId = gen;
  }

  _accept(rec) {
    const lineage = this.current;
    lineage.readings.push(cloneReading(rec));
    lineage.lastSeq = rec.seq;
    this.accepted += 1;
    return { ok: true };
  }

  _reject(entry) {
    this.rejections.push(entry);
    return { ok: false, accepted: false, rejection: entry };
  }
}

/** 对状态快照做结构性不变量检查，返回 [{id,label,ok}]。 */
export function checkInvariants(state) {
  const checks = [];
  for (const lineage of state.lineages) {
    const seqs = lineage.readings.map((r) => r.seq);
    const contiguous = seqs.every((s, i) => s === i + 1);
    checks.push({
      id: `contiguous-${lineage.gen}`,
      label: `G${lineage.gen} 序号严格连续 1–${lineage.lastSeq}`,
      ok: contiguous && lineage.lastSeq === lineage.readings.length,
    });
    checks.push({
      id: `same-gen-${lineage.gen}`,
      label: `G${lineage.gen} 表内记录代号全部为 G${lineage.gen}`,
      ok: lineage.readings.every((r) => r.gen === lineage.gen),
    });
  }
  if (state.current) {
    checks.push({
      id: 'current-is-active',
      label: `主表当前代 = G${state.currentGenId}，且不含旧代尾数`,
      ok: state.current.readings.every((r) => r.gen === state.currentGenId),
    });
  } else {
    checks.push({ id: 'current-empty', label: '尚未接收任何读数', ok: true });
  }
  return checks;
}
