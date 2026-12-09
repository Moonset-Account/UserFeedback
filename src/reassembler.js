// 重组器：按原序号去重、收齐后还原完整内容，按 4 块分组（末组可不足 4 块）。

import { CHUNK_SIZE, fnv1a } from './data.js';

export const GROUP_SIZE = 4;

export class Reassembler {
  /**
   * @param {number} total 本批预期块数
   * @param {(state: object) => void} [onProgress] 每块新收入时回调
   */
  constructor(total, onProgress = null) {
    if (!Number.isInteger(total) || total <= 0) {
      throw new RangeError(`total 必须为正整数，收到: ${total}`);
    }
    this.total = total;
    this.onProgress = onProgress;
    /** @type {Map<number, Uint8Array>} 序号 -> 正文，天然去重 */
    this.chunks = new Map();
    this.duplicates = []; // 记录被丢弃的重复到达序号
  }

  get receivedUnique() {
    return this.chunks.size;
  }

  get complete() {
    return this.chunks.size === this.total;
  }

  /**
   * 收入一块。重复序号（重传）只保留第一次，且不会再驱动一次信用。
   * @returns {boolean} true=首次收入；false=重复丢弃
   */
  accept(seq, payload) {
    if (!Number.isInteger(seq) || seq < 1 || seq > this.total) {
      throw new RangeError(`非法序号: ${seq}（合法范围 1..${this.total}）`);
    }
    if (!(payload instanceof Uint8Array) || payload.length !== CHUNK_SIZE) {
      throw new RangeError(`块 ${seq} 正文长度必须恰好为 ${CHUNK_SIZE} 字节`);
    }
    if (this.chunks.has(seq)) {
      this.duplicates.push(seq);
      return false;
    }
    this.chunks.set(seq, payload);
    if (this.onProgress) {
      this.onProgress({
        received: this.chunks.size,
        total: this.total,
        seq,
        duplicates: this.duplicates.length,
      });
    }
    return true;
  }

  /** 按原序号输出每块正文。 */
  orderedChunks() {
    return Array.from({ length: this.total }, (_, i) => {
      const payload = this.chunks.get(i + 1);
      if (!payload) throw new Error(`缺少序号 ${i + 1}，尚未到齐`);
      return { seq: i + 1, payload };
    });
  }

  /** 按 4 块分组；最后一组可以只有 1..3 块。 */
  groups() {
    const ordered = this.orderedChunks();
    const out = [];
    for (let i = 0; i < ordered.length; i += GROUP_SIZE) {
      out.push(ordered.slice(i, i + GROUP_SIZE));
    }
    return out;
  }

  /** 拼接完整内容。 */
  assemble() {
    const out = new Uint8Array(this.total * CHUNK_SIZE);
    for (const { seq, payload } of this.orderedChunks()) {
      out.set(payload, (seq - 1) * CHUNK_SIZE);
    }
    return out;
  }

  /** 与来源批次逐字节比对，返回校验信息。 */
  verify(sourceBatch) {
    const assembled = this.assemble();
    const source = new Uint8Array(this.total * CHUNK_SIZE);
    for (const { seq, payload } of sourceBatch) {
      source.set(payload, (seq - 1) * CHUNK_SIZE);
    }
    let byteOk = assembled.length === source.length;
    if (byteOk) {
      for (let i = 0; i < assembled.length; i++) {
        if (assembled[i] !== source[i]) {
          byteOk = false;
          break;
        }
      }
    }
    return {
      byteOk,
      checksum: fnv1a(assembled),
      bytes: assembled.length,
    };
  }
}
