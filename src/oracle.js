// 参考实现（测试预言机）：与 src/receiver.js 完全独立的另一条实现路线。
// 用 offset->byte 的 Map 记录到达情况，用平台内置 TextDecoder 做解码；
// 不完整的 UTF-8 尾在连接未关时显式保留，不产生替换符。

import { completePrefixLength } from './utf8.js';

export class OracleStream {
  constructor(onText) {
    this._bytes = new Map(); // offset -> byte value
    this._frontier = 0;      // 连续到达边界（held 尾也在边界之内）
    this._held = new Uint8Array(0);
    this._text = '';
    this._closed = false;
    this._onText = typeof onText === 'function' ? onText : null;
    this.duplicateBytes = 0;
  }

  get text() { return this._text; }
  get frontier() { return this._frontier; }
  get closed() { return this._closed; }
  get heldBytes() { return this._held.length; }

  ingest(offset, bytes) {
    if (this._closed) throw new Error('stream already closed');
    let accepted = 0;
    let duplicate = 0;
    for (let i = 0; i < bytes.length; i++) {
      const pos = offset + i;
      if (this._bytes.has(pos)) {
        if (this._bytes.get(pos) !== bytes[i]) {
          throw new Error(`conflicting bytes at offset ${pos}`);
        }
        duplicate++;
        continue;
      }
      this._bytes.set(pos, bytes[i]);
      accepted++;
    }
    this.duplicateBytes += duplicate;

    // 收集从 frontier 起的连续字节（含与 held 拼接后的整段）
    let contig = this._held.slice();
    while (this._bytes.has(this._frontier)) {
      const add = [];
      while (this._bytes.has(this._frontier)) {
        add.push(this._bytes.get(this._frontier));
        this._frontier++;
      }
      if (add.length) {
        const merged = new Uint8Array(contig.length + add.length);
        merged.set(contig, 0);
        merged.set(Uint8Array.from(add), contig.length);
        contig = merged;
      }
    }

    // 连接未关：只发布从起点开始的完整字符，不完整尾保留
    const cut = completePrefixLength(contig);
    const complete = contig.subarray(0, cut);
    this._held = contig.subarray(cut);
    if (complete.length > 0) {
      const dec = new TextDecoder('utf-8', { fatal: false });
      const piece = dec.decode(complete, { stream: false });
      this._text += piece;
      if (piece && this._onText) this._onText(piece);
    }
    return { accepted, duplicate };
  }

  close() {
    if (this._closed) return this._text;
    if ([...this._bytes.keys()].some((p) => p >= this._frontier)) {
      throw new Error('cannot close: gap never filled');
    }
    // 关闭时残缺尾交给非 fatal TextDecoder：整个不完整序列只产出一个 U+FFFD
    if (this._held.length > 0) {
      const dec = new TextDecoder('utf-8', { fatal: false });
      const repl = dec.decode(this._held, { stream: false });
      this._text += repl;
      if (this._onText) this._onText(repl);
      this._held = new Uint8Array(0);
    }
    this._closed = true;
    return this._text;
  }
}

// 朴素实现：复现题面描述的缺陷——每个片段到达即独立解码拼接，
// 不按偏移做连续重组。用于页面演示“屏幕文字偏离连续原文”。
export class NaiveChunkStream {
  constructor() {
    this._text = '';
  }
  get text() { return this._text; }
  // eslint-disable-next-line no-unused-vars
  ingest(offset, bytes) {
    this._text += new TextDecoder('utf-8', { fatal: false }).decode(bytes);
  }
  close() { return this._text; }
}
