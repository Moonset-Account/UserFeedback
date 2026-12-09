// 接收层：按字节偏移重组字幕片段。
//
// 规则（题面）：
//  1. 片段携带绝对字节偏移，可能重传（重复/部分重叠），也可能后半段先到；
//  2. 连接未关时，每次收片后屏幕文字必须等于“从起点连续且完整字符”的前缀，
//     重复区不得再次发布；
//  3. 不完整的 UTF-8 尾字符在连接未关时原样保留，不产生替换符；
//  4. 连接关闭时，若尾部仍有不完整字符，整个不完整尾只替换一次 U+FFFD；
//  5. 缺口最长 6 字节（由交付侧保证，接收侧提供可观测统计）；
//  6. 待发布的“唯一字节”峰值受约束（32/45 段回放 ≤ 12 字节）。

import { decodePrefix } from './utf8.js';

function concat(a, b) {
  const out = new Uint8Array(a.length + b.length);
  out.set(a, 0);
  out.set(b, a.length);
  return out;
}

export class StreamClosedError extends Error {
  constructor() {
    super('stream already closed');
    this.name = 'StreamClosedError';
  }
}

export class ByteConflictError extends Error {
  constructor(offset) {
    super(`conflicting bytes at offset ${offset}`);
    this.name = 'ByteConflictError';
    this.offset = offset;
  }
}

export class SubtitleByteStream {
  /**
   * @param {(text: string) => void} [onText]  每次新发布完整字符时回调（不重复发布）
   */
  constructor(onText) {
    this._onText = typeof onText === 'function' ? onText : null;
    this._frontier = 0;          // 已连续收到（含保留的不完整尾）的最大字节偏移
    this._held = new Uint8Array(0); // 停在不完整 UTF-8 序列上的连续尾字节
    this._pending = new Map();   // 缺口之后到达的片段：offset -> Uint8Array（互不重叠）
    this._text = '';             // 已发布文本（始终是原文从起点开始的连续前缀）
    this._closed = false;
    this._tailReplaced = false;
    // —— 可观测统计 ——
    this.ingestedChunks = 0;     // ingest 调用次数（去掉纯重复后的有效投递由测试另算）
    this.duplicateBytes = 0;     // 重复投递被丢弃的字节数
    this.maxPendingUniqueBytes = 0; // 待发布唯一字节峰值（gap 片段 + 不完整尾）
    this.maxGapBytes = 0;        // 当前缺口最大长度（观测，约束 ≤ 6）
    this.events = [];            // 内部事件轨迹，供页面/测试展示
  }

  /** 已发布的连续完整文本 */
  get text() { return this._text; }

  /** 已连续确认到的字节偏移（含保留中的不完整尾） */
  get frontier() { return this._frontier; }

  /** 连接是否已关闭 */
  get closed() { return this._closed; }

  /**
   * 当前接收层“待发布”的唯一字节数：
   * 缺口后片段的唯一字节 + 连续区末尾保留的不完整字符字节。
   */
  get pendingUniqueBytes() {
    let n = 0;
    for (const chunk of this._pending.values()) n += chunk.length;
    return n + this._held.length;
  }

  get stats() {
    return {
      frontier: this._frontier,
      heldBytes: this._held.length,
      gapBytes: this._gapSize(),
      gapChunks: this._pending.size,
      pendingUniqueBytes: this.pendingUniqueBytes,
      maxPendingUniqueBytes: this.maxPendingUniqueBytes,
      maxGapBytes: this.maxGapBytes,
      duplicateBytes: this.duplicateBytes,
      closed: this._closed,
      textLength: this._text.length,
      codePointCount: this._text ? Array.from(this._text).length : 0,
    };
  }

  _gapSize() {
    let min = Infinity;
    for (const off of this._pending.keys()) {
      if (off < min) min = off;
    }
    return min === Infinity ? 0 : min - this._frontier;
  }

  _record(kind, detail) {
    this.events.push({ kind, ...detail, stats: this.stats });
  }

  /**
   * 投递一个字节片段。
   * @param {number} offset 该片段首字节在整条字幕中的绝对偏移
   * @param {Uint8Array} bytes
   * @returns {{accepted:number, duplicate:number}}
   */
  ingest(offset, bytes) {
    if (this._closed) throw new StreamClosedError();
    if (!Number.isInteger(offset) || offset < 0) {
      throw new RangeError('offset must be a non-negative integer');
    }
    this.ingestedChunks++;

    let data = bytes instanceof Uint8Array ? bytes : Uint8Array.from(bytes);
    let dup = 0;

    // ① 已连续确认区（frontier 之前）：整段或前缀属于重复投递，绝不再次发布
    if (offset < this._frontier) {
      const overlap = Math.min(this._frontier - offset, data.length);
      dup += overlap;
      offset += overlap;
      data = data.subarray(overlap);
      if (data.length === 0) {
        this.duplicateBytes += dup;
        this._record('duplicate', { duplicateBytes: dup });
        return { accepted: 0, duplicate: dup };
      }
    }

    // ② 命中连续区尾部保留的不完整字符：与 held 重叠的部分仍按重复处理
    if (offset === this._frontier && this._held.length > 0) {
      const overlap = Math.min(this._held.length, data.length);
      dup += overlap;
      data = data.subarray(overlap);
      offset += overlap;
      if (data.length === 0) {
        this.duplicateBytes += dup;
        this._record('duplicate', { duplicateBytes: dup });
        return { accepted: 0, duplicate: dup };
      }
    }

    // ③ 与已缓存的缺口片段去重/裁剪（重传可能与缓存部分重叠）
    for (const [po, pb] of [...this._pending]) {
      const end = offset + data.length;
      const pend = po + pb.length;
      if (end <= po || offset >= pend) continue; // 不相交
      if (offset === po && end === pend) {
        // 完全相同的重传：校验一致性后整体丢弃
        if (data.some((v, i) => v !== pb[i])) throw new ByteConflictError(po);
        dup += data.length;
        data = data.subarray(data.length);
        break;
      }
      if (offset <= po && end >= pend) {
        // 新片段覆盖旧片段，旧片段整体作废
        if (offset < po) dup += 0; // 旧片段本来就在 gap 后，不属重复计数
        this._pending.delete(po);
        continue;
      }
      if (offset >= po && end <= pend) {
        // 新片段是旧片段的子集重传
        const sub = pb.subarray(offset - po, offset - po + data.length);
        if (data.some((v, i) => v !== sub[i])) throw new ByteConflictError(offset);
        dup += data.length;
        data = data.subarray(data.length);
        break;
      }
      // 部分相交：按重叠区裁剪新片段（重传补齐缺口一侧的情形）
      if (offset < po) {
        const cut = pend - offset;
        data = data.subarray(0, data.length - cut);
        dup += cut;
      } else {
        const cut = end - po;
        data = data.subarray(cut);
        offset += cut;
        dup += cut;
      }
    }

    this.duplicateBytes += dup;
    if (data.length === 0) {
      this._record('duplicate', { duplicateBytes: dup });
      return { accepted: 0, duplicate: dup };
    }

    // ④ 入队：贴住连续区则直接 drain，否则进入缺口缓存（后半段先到）
    if (offset === this._frontier) {
      this._held = concat(this._held, data);
      this._frontier += data.length;
      this._record('contiguous', { bytes: data.length });
    } else if (offset > this._frontier) {
      this._pending.set(offset, data.slice());
      this._record('buffered', { offset, bytes: data.length });
    } else {
      // offset < frontier 且与 held 关系异常属于内部不变量破坏
      throw new ByteConflictError(offset);
    }

    this._drain();
    this._updatePeaks();
    return { accepted: data.length, duplicate: dup };
  }

  _drain() {
    // 1) 先把连续字节中“完整”的 UTF-8 字符发布出去，不完整尾保留
    if (this._held.length > 0) {
      const r = decodePrefix(this._held);
      if (r.invalid) throw new ByteConflictError(this._frontier - this._held.length);
      if (r.consumed > 0) {
        this._held = this._held.subarray(r.consumed);
        if (r.text) {
          this._text += r.text;
          if (this._onText) this._onText(r.text);
          this._record('publish', { chars: Array.from(r.text).length, bytes: r.consumed });
        }
      }
    }

    // 2) 缺口被后续片段补齐后，级联合并缓存片段
    let progressed = true;
    while (progressed) {
      progressed = false;
      const next = this._pending.get(this._frontier);
      if (next) {
        this._pending.delete(this._frontier);
        this._held = concat(this._held, next);
        this._frontier += next.length;
        this._record('gap-filled', { bytes: next.length });
        progressed = true;

        const r = decodePrefix(this._held);
        if (r.invalid) throw new ByteConflictError(this._frontier - this._held.length);
        if (r.consumed > 0) {
          this._held = this._held.subarray(r.consumed);
          if (r.text) {
            this._text += r.text;
            if (this._onText) this._onText(r.text);
            this._record('publish', { chars: Array.from(r.text).length, bytes: r.consumed });
          }
        }
      }
    }
  }

  _updatePeaks() {
    const pending = this.pendingUniqueBytes;
    if (pending > this.maxPendingUniqueBytes) this.maxPendingUniqueBytes = pending;
    const gap = this._gapSize();
    if (gap > this.maxGapBytes) this.maxGapBytes = gap;
  }

  /**
   * 关闭连接。尾部若仍停在不完整 UTF-8 序列上，只替换一次 U+FFFD；
   * 若还有未补齐的缺口，抛出错误（题目交付保证不会发生）。
   */
  close() {
    if (this._closed) return this._text;
    if (this._gapSize() > 0) {
      throw new Error(`cannot close: ${this._gapSize()}-byte gap never filled`);
    }
    if (this._held.length > 0 && !this._tailReplaced) {
      this._tailReplaced = true;
      this._held = new Uint8Array(0);
      this._text += '�';
      if (this._onText) this._onText('�');
      this._record('tail-replacement', { replacement: 'U+FFFD' });
    }
    this._closed = true;
    this._record('close', {});
    return this._text;
  }
}
