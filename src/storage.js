/*
 * 底层原语：SHA-256 计算与内存版内容寻址存储（CAS）。
 * CAS 只以哈希为键存放二进制字节，相同字节天然只存一份，
 * 同名不同内容会得到不同哈希，因此不会互相覆盖。
 */

const HEX = '0123456789abcdef';

export function bytesToHex(buffer) {
  const view = new Uint8Array(buffer);
  let out = '';
  for (let i = 0; i < view.length; i++) {
    out += HEX[view[i] >> 4] + HEX[view[i] & 0x0f];
  }
  return out;
}

export async function sha256Hex(data) {
  const bytes = data instanceof Uint8Array ? data : new Uint8Array(data);
  const digest = await crypto.subtle.digest('SHA-256', bytes);
  return bytesToHex(digest);
}

export function byteLengthOf(data) {
  return data instanceof Uint8Array ? data.byteLength : new Uint8Array(data).byteLength;
}

/* 内存 CAS：Map<hashHex, Uint8Array>，同时统计已持久化字节数 */
export class MemoryCAS {
  constructor() {
    this._blobs = new Map();
  }

  async get(hash) {
    const blob = this._blobs.get(hash);
    return blob === undefined ? null : blob;
  }

  /* 已存在则不重复写入，返回 [hash, 是否新写入] */
  async put(hash, data) {
    if (this._blobs.has(hash)) return [hash, false];
    const bytes = data instanceof Uint8Array ? data : new Uint8Array(data);
    this._blobs.set(hash, bytes);
    return [hash, true];
  }

  async has(hash) {
    return this._blobs.has(hash);
  }

  async keys() {
    return [...this._blobs.keys()];
  }

  async size() {
    return this._blobs.size;
  }

  /* 附件区真实占用的二进制字节总量（只数唯一内容） */
  async totalBytes() {
    let total = 0;
    for (const blob of this._blobs.values()) total += blob.byteLength;
    return total;
  }

  async clear() {
    this._blobs.clear();
  }
}
