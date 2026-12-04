import { createHash } from 'node:crypto';

/**
 * 半双工保密会话转录记录器。
 *
 * 模型：
 * - 每条逻辑消息由 (round, msgSeq) 标识，带方向（A2B / B2A）。
 * - 消息可分片到达，分片携带字节偏移；final 分片确立消息总长度。
 * - 同一轮内双方交替发送：只有当前持有发送权的一方的分片被接受；
 *   应用层通过显式 yieldTurn 让出发送权。
 * - 逐轮摘要只依赖完整逻辑消息的 msgSeq 顺序、方向与字节长度，
 *   与流片切法无关。
 * - 完全相同的分片重发被接受（幂等）；内容矛盾、final 长度冲突、
 *   未移交发送权就换方向，都会锁住该轮（终态）。
 * - 握手回执引用“截至上一条完整消息”的摘要；存在未收齐的跨分片
 *   消息时回执只缓存，不能使该轮完成。
 */

export const Direction = Object.freeze({
  A2B: 'A2B',
  B2A: 'B2A',
});

const DIRECTIONS = new Set(Object.values(Direction));

export const Status = Object.freeze({
  ACCEPTED: 'accepted',   // 分片被接受（带来新字节）
  DUPLICATE: 'duplicate', // 完全相同（或完全被覆盖）的重发
  LOCKED: 'locked',       // 该轮已锁（本次调用可能触发了锁）
  CACHED: 'cached',       // 回执已缓存（有未收齐消息，不能完成该轮）
  MISMATCH: 'mismatch',   // 回执已缓存但与当前摘要不符
  COMPLETE: 'complete',   // 该轮已完成
});

function opposite(direction) {
  return direction === Direction.A2B ? Direction.B2A : Direction.A2B;
}

function toBuffer(bytes) {
  if (bytes instanceof Uint8Array) return Buffer.from(bytes);
  throw new TypeError('bytes must be a Uint8Array/Buffer');
}

function assertNonNegInt(value, name) {
  if (!Number.isInteger(value) || value < 0) {
    throw new RangeError(`${name} must be a non-negative integer`);
  }
}

/** [offset, end) 是否已被既有分片的并集完全覆盖 */
function isCovered(fragments, offset, end) {
  if (offset >= end) return true;
  let pos = offset;
  const sorted = [...fragments].sort((a, b) => a.offset - b.offset);
  for (const f of sorted) {
    const fEnd = f.offset + f.bytes.length;
    if (fEnd <= pos) continue;
    if (f.offset > pos) return false;
    pos = fEnd;
    if (pos >= end) return true;
  }
  return pos >= end;
}

class LogicalMessage {
  constructor(msgSeq, direction) {
    this.msgSeq = msgSeq;
    this.direction = direction;
    this.fragments = []; // {offset, bytes:Buffer}，互不一致性已校验
    this.finalLength = null; // final 分片确立的总长度
    this.complete = false;
    this.length = null;
  }
}

class RoundState {
  constructor(round, initialTurn) {
    this.round = round;
    this.turn = initialTurn;
    this.locked = false;
    this.lockReason = null;
    this.complete = false;
    this.messages = new Map(); // msgSeq -> LogicalMessage
    this.receipts = []; // 缓存的回执摘要（hex 字符串）
  }
}

export class TranscriptRecorder {
  /**
   * @param {object} [options]
   * @param {'A2B'|'B2A'} [options.initialTurn='A2B'] 每轮开始时的发送权持有方
   */
  constructor({ initialTurn = Direction.A2B } = {}) {
    if (!DIRECTIONS.has(initialTurn)) {
      throw new TypeError(`invalid initialTurn: ${initialTurn}`);
    }
    this.initialTurn = initialTurn;
    this.rounds = new Map(); // round -> RoundState
  }

  #roundState(round, create = true) {
    assertNonNegInt(round, 'round');
    let state = this.rounds.get(round);
    if (!state && create) {
      state = new RoundState(round, this.initialTurn);
      this.rounds.set(round, state);
    }
    return state;
  }

  #lock(state, reason) {
    state.locked = true;
    state.lockReason = reason;
    return { status: Status.LOCKED, round: state.round, reason };
  }

  /**
   * 分类一个分片相对既有消息的状态：
   * 'contradiction' | 'duplicate' | 'new'
   */
  #classify(msg, offset, bytes, final) {
    const end = offset + bytes.length;
    if (final && msg.finalLength !== null && msg.finalLength !== end) {
      return 'contradiction';
    }
    if (msg.finalLength !== null && end > msg.finalLength) {
      return 'contradiction';
    }
    for (const f of msg.fragments) {
      const fEnd = f.offset + f.bytes.length;
      const lo = Math.max(offset, f.offset);
      const hi = Math.min(end, fEnd);
      if (lo < hi) {
        const a = bytes.subarray(lo - offset, hi - offset);
        const b = f.bytes.subarray(lo - f.offset, hi - f.offset);
        if (!a.equals(b)) return 'contradiction';
      }
    }
    const addsInfo =
      (final && msg.finalLength === null) ||
      !isCovered(msg.fragments, offset, end);
    return addsInfo ? 'new' : 'duplicate';
  }

  #checkComplete(msg) {
    if (msg.complete || msg.finalLength === null) return;
    if (isCovered(msg.fragments, 0, msg.finalLength)) {
      msg.complete = true;
      msg.length = msg.finalLength;
    }
  }

  #hasIncomplete(state) {
    for (const msg of state.messages.values()) {
      if (!msg.complete) return true;
    }
    return false;
  }

  /** 截至上一条完整消息的逐轮摘要（按 msgSeq 排序，与分片切法无关） */
  #digestOf(state) {
    const h = createHash('sha256');
    h.update(`transcript/v1\nround=${state.round}\n`);
    const complete = [...state.messages.values()]
      .filter((m) => m.complete)
      .sort((a, b) => a.msgSeq - b.msgSeq);
    for (const m of complete) {
      h.update(`${m.msgSeq}|${m.direction}|${m.length}\n`);
    }
    return h.digest('hex');
  }

  #tryComplete(state) {
    if (state.complete) return { status: Status.COMPLETE, round: state.round };
    if (this.#hasIncomplete(state)) {
      // 有跨分片消息未收齐：回执只能缓存，不能使该轮完成
      return { status: Status.CACHED, round: state.round };
    }
    const current = this.#digestOf(state);
    if (state.receipts.includes(current)) {
      state.complete = true;
      return { status: Status.COMPLETE, round: state.round, digest: current };
    }
    return { status: Status.MISMATCH, round: state.round, digest: current };
  }

  /**
   * 录入一个消息分片。
   * @param {object} frag
   * @param {number} frag.round 轮号
   * @param {'A2B'|'B2A'} frag.direction 方向
   * @param {number} frag.msgSeq 消息序
   * @param {number} frag.offset 分片在逻辑消息内的字节偏移
   * @param {Uint8Array} frag.bytes 分片内容
   * @param {boolean} [frag.final=false] 是否为末片（确立消息总长度）
   * @returns {{status:string, round:number, reason?:string}}
   */
  ingestFragment({ round, direction, msgSeq, offset, bytes, final = false }) {
    if (!DIRECTIONS.has(direction)) {
      throw new TypeError(`invalid direction: ${direction}`);
    }
    assertNonNegInt(msgSeq, 'msgSeq');
    assertNonNegInt(offset, 'offset');
    const buf = toBuffer(bytes);

    const state = this.#roundState(round);
    if (state.locked) {
      return { status: Status.LOCKED, round, reason: state.lockReason };
    }
    if (direction !== state.turn) {
      return this.#lock(state, 'direction-change-without-yield');
    }

    let msg = state.messages.get(msgSeq);
    if (msg && msg.direction !== direction) {
      return this.#lock(state, 'message-direction-conflict');
    }

    if (state.complete) {
      // 轮已完成：仅接受完全相同分片的重发
      if (!msg) return this.#lock(state, 'new-message-after-complete');
      const cls = this.#classify(msg, offset, buf, final);
      if (cls !== 'duplicate') {
        return this.#lock(state, 'new-data-after-complete');
      }
      return { status: Status.DUPLICATE, round };
    }

    if (!msg) {
      msg = new LogicalMessage(msgSeq, direction);
      state.messages.set(msgSeq, msg);
    }

    const cls = this.#classify(msg, offset, buf, final);
    if (cls === 'contradiction') {
      return this.#lock(state, 'fragment-content-conflict');
    }
    if (final) msg.finalLength = offset + buf.length;
    if (cls === 'new') {
      msg.fragments.push({ offset, bytes: Buffer.from(buf) });
    }
    const wasComplete = msg.complete;
    this.#checkComplete(msg);
    let completion = null;
    if (!wasComplete && msg.complete) {
      // 消息刚收齐：用缓存的回执重新尝试完成该轮
      completion = this.#tryComplete(state);
    }
    return {
      status: cls === 'new' ? Status.ACCEPTED : Status.DUPLICATE,
      round,
      ...(completion && completion.status === Status.COMPLETE
        ? { roundComplete: true }
        : {}),
    };
  }

  /**
   * 应用层显式让出发送权。
   * @param {object} msg
   * @param {number} msg.round 轮号
   * @param {'A2B'|'B2A'} msg.direction 当前持有发送权、执行让出的一方
   */
  yieldTurn({ round, direction }) {
    if (!DIRECTIONS.has(direction)) {
      throw new TypeError(`invalid direction: ${direction}`);
    }
    const state = this.#roundState(round);
    if (state.locked) {
      return { status: Status.LOCKED, round, reason: state.lockReason };
    }
    if (direction !== state.turn) {
      return this.#lock(state, 'yield-by-non-turn-holder');
    }
    state.turn = opposite(direction);
    return { status: Status.ACCEPTED, round, turn: state.turn };
  }

  /**
   * 提交握手回执。回执引用“截至上一条完整消息”的摘要。
   * 若仍有跨分片消息未收齐，回执被缓存且不能使该轮完成；
   * 之后每当有消息收齐，会用缓存回执重新尝试完成。
   * @param {object} receipt
   * @param {number} receipt.round 轮号
   * @param {string} receipt.digest 对端观察到的摘要（hex）
   */
  submitReceipt({ round, digest }) {
    if (typeof digest !== 'string' || digest.length === 0) {
      throw new TypeError('digest must be a non-empty string');
    }
    const state = this.#roundState(round);
    if (state.locked) {
      return { status: Status.LOCKED, round, reason: state.lockReason };
    }
    state.receipts.push(digest);
    return this.#tryComplete(state);
  }

  /** 当前“截至上一条完整消息”的逐轮摘要（hex）；未知轮返回 null */
  digest(round) {
    const state = this.#roundState(round, false);
    if (!state) return null;
    return this.#digestOf(state);
  }

  isLocked(round) {
    const state = this.#roundState(round, false);
    return state ? state.locked : false;
  }

  isComplete(round) {
    const state = this.#roundState(round, false);
    return state ? state.complete : false;
  }

  /** 轮状态快照（调试用） */
  roundState(round) {
    const state = this.#roundState(round, false);
    if (!state) return null;
    return {
      round: state.round,
      turn: state.turn,
      locked: state.locked,
      lockReason: state.lockReason,
      complete: state.complete,
      pendingMessages: [...state.messages.values()]
        .filter((m) => !m.complete)
        .map((m) => m.msgSeq)
        .sort((a, b) => a - b),
      completeMessages: [...state.messages.values()]
        .filter((m) => m.complete)
        .map((m) => m.msgSeq)
        .sort((a, b) => a - b),
      cachedReceipts: state.receipts.length,
    };
  }
}
