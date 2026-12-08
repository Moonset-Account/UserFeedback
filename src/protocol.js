// src/protocol.js
// 草稿分段投递的纯前端核心：UTF-8 字节切分、段帧编码、本地预览接收端。
// 不依赖 DOM / 第三方库，浏览器与 Node 测试共用同一份实现。
//
// 题面常量（合成验收口径）：
//   每段 48 字节；32 段样本 = 1536 字节，可逐段拼回原文；
//   事故线路朴素重传多传 1824 字节 = 38 * 48；
//   两版各 32 段、各中断一次，成功传输正文总量上限 = 2 * 1536 = 3072；
//   45 段回放 = 2160 字节，仍须完整拼回。

export const CHUNK_SIZE = 48;
export const CANONICAL_SEGMENT_COUNT = 32;
export const CANONICAL_BODY_BYTES = CHUNK_SIZE * CANONICAL_SEGMENT_COUNT; // 1536
export const INCIDENT_EXTRA_BYTES = 1824; // 题面给出的事故多传正文
export const INCIDENT_EXTRA_SEGMENTS = INCIDENT_EXTRA_BYTES / CHUNK_SIZE; // 38
export const REPLAY45_SEGMENT_COUNT = 45;
export const REPLAY45_BODY_BYTES = CHUNK_SIZE * REPLAY45_SEGMENT_COUNT; // 2160
export const TWO_VERSIONS_BUDGET_BYTES = CANONICAL_BODY_BYTES * 2; // 3072

const encoder = new TextEncoder();
const decoder = new TextDecoder('utf-8');

export function utf8Bytes(text) {
  return encoder.encode(String(text ?? ''));
}

export function decodeBytes(bytes) {
  return decoder.decode(bytes);
}

export function bytesEqual(a, b) {
  if (!a || !b || a.length !== b.length) return false;
  for (let i = 0; i < a.length; i += 1) {
    if (a[i] !== b[i]) return false;
  }
  return true;
}

// FNV-1a 32 位校验和：仅用于检测线路损坏/错段，不是安全机制。
export function fnv1a(bytes) {
  let h = 0x811c9dc5;
  for (let i = 0; i < bytes.length; i += 1) {
    h ^= bytes[i];
    h = Math.imul(h, 0x01000193);
  }
  return (h >>> 0).toString(16).padStart(8, '0');
}

// 按 UTF-8 字节固定切分。多字节字符允许跨段——接收端按序拼接全部字节后
// 再一次性 UTF-8 解码，因此拼回结果与原文逐字节一致。
export function splitIntoSegments(text, chunkSize = CHUNK_SIZE) {
  if (!Number.isInteger(chunkSize) || chunkSize <= 0) {
    throw new RangeError('chunkSize 必须是正整数');
  }
  const bytes = utf8Bytes(text);
  const segments = [];
  for (let offset = 0; offset < bytes.length; offset += chunkSize) {
    segments.push(bytes.subarray(offset, Math.min(offset + chunkSize, bytes.length)));
  }
  return {
    text: String(text ?? ''),
    bytes,
    segments,
    totalBytes: bytes.length,
    segmentCount: segments.length,
    chunkSize,
  };
}

export function frameKey(versionId, index) {
  return `${versionId}#${index}`;
}

// 构造一帧段数据。data 复制一份，避免线路故障注入污染发送方原始段。
export function encodeFrame({ versionId, index, total, data }) {
  if (typeof versionId !== 'string' || versionId.length === 0) {
    throw new TypeError('versionId 必须是非空字符串');
  }
  if (!Number.isInteger(index) || index < 0) throw new RangeError('index 非法');
  if (!Number.isInteger(total) || total < 0) throw new RangeError('total 非法');
  const payload = data instanceof Uint8Array ? data.slice() : Uint8Array.from(data);
  return {
    v: versionId,
    i: index,
    n: total,
    len: payload.length,
    cksum: fnv1a(payload),
    data: payload,
  };
}

/**
 * 本地预览接收端。
 * 关键不变量：段只按 (versionId, index) 命名空间存放；
 * 上一版的同序段永远不会进入新版的拼接结果。
 */
export class PreviewReceiver {
  constructor() {
    /** @type {Map<string, {total:number|null, chunks:Map<number,{data:Uint8Array,cksum:string,len:number}>}>} */
    this.versions = new Map();
    this.ingestCalls = 0;
    this.storedFrames = 0; // 首次入库的唯一段帧数
    this.duplicateFrames = 0; // 重复投递帧数
    this.rejectedFrames = 0; // 校验/格式拒绝帧数
  }

  _ensureVersion(versionId, total) {
    let version = this.versions.get(versionId);
    if (!version) {
      version = { total: Number.isInteger(total) ? total : null, chunks: new Map() };
      this.versions.set(versionId, version);
    }
    if (Number.isInteger(total)) {
      if (version.total !== null && version.total !== total) {
        // 同一 versionId 出现不同总段数属于会话串用，拒绝。
        return { version, totalConflict: true };
      }
      version.total = total;
    }
    return { version, totalConflict: false };
  }

  /** 显式开启一个版本会话（空草稿 total=0 时也能进入完整态）。 */
  beginVersion(versionId, total) {
    return this._ensureVersion(versionId, total);
  }

  ingest(frame) {
    this.ingestCalls += 1;
    if (!frame || typeof frame.v !== 'string' || !Number.isInteger(frame.i) || !Number.isInteger(frame.n)) {
      this.rejectedFrames += 1;
      return { accepted: false, reason: 'MALFORMED_FRAME' };
    }
    const { version, totalConflict } = this._ensureVersion(frame.v, frame.n);
    if (totalConflict) {
      this.rejectedFrames += 1;
      return { accepted: false, reason: 'TOTAL_MISMATCH' };
    }
    if (frame.i < 0 || frame.i >= frame.n) {
      this.rejectedFrames += 1;
      return { accepted: false, reason: 'INDEX_OUT_OF_RANGE' };
    }
    if (!frame.data || !Number.isInteger(frame.len) || frame.len !== frame.data.length) {
      this.rejectedFrames += 1;
      return { accepted: false, reason: 'LENGTH_MISMATCH' };
    }
    const checksum = fnv1a(frame.data);
    if (checksum !== frame.cksum) {
      this.rejectedFrames += 1;
      return { accepted: false, reason: 'BAD_CHECKSUM', key: frameKey(frame.v, frame.i) };
    }

    const existing = version.chunks.get(frame.i);
    if (existing) {
      const sameContent = existing.cksum === frame.cksum && bytesEqual(existing.data, frame.data);
      this.duplicateFrames += 1;
      return {
        accepted: true,
        duplicate: true,
        sameContent,
        reason: sameContent ? 'DUPLICATE' : 'CONFLICTING_DUPLICATE',
        ack: { v: frame.v, i: frame.i, cksum: frame.cksum },
      };
    }

    version.chunks.set(frame.i, { data: frame.data.slice(), cksum: frame.cksum, len: frame.len });
    this.storedFrames += 1;
    return { accepted: true, duplicate: false, reason: 'STORED', ack: { v: frame.v, i: frame.i, cksum: frame.cksum } };
  }

  hasChunk(versionId, index) {
    return this.versions.get(versionId)?.chunks.has(index) ?? false;
  }

  receivedCount(versionId) {
    return this.versions.get(versionId)?.chunks.size ?? 0;
  }

  /** 恢复时发送方先同步该检查点，只补缺失段。 */
  checkpoint(versionId) {
    const version = this.versions.get(versionId);
    if (!version) return { versionId, total: null, received: [], missing: [] };
    const received = [...version.chunks.keys()].sort((a, b) => a - b);
    const missing = [];
    if (version.total !== null) {
      for (let i = 0; i < version.total; i += 1) {
        if (!version.chunks.has(i)) missing.push(i);
      }
    }
    return { versionId, total: version.total, received, missing };
  }

  isComplete(versionId) {
    const version = this.versions.get(versionId);
    return Boolean(version && version.total !== null && version.chunks.size === version.total);
  }

  missingIndices(versionId) {
    return this.checkpoint(versionId).missing;
  }

  uniqueBodyBytes(versionId) {
    const version = this.versions.get(versionId);
    if (!version) return 0;
    let sum = 0;
    for (const chunk of version.chunks.values()) sum += chunk.len;
    return sum;
  }

  allUniqueBodyBytes() {
    let sum = 0;
    for (const versionId of this.versions.keys()) sum += this.uniqueBodyBytes(versionId);
    return sum;
  }

  versionIds() {
    return [...this.versions.keys()];
  }

  /** 按序号顺序拼接该版本的全部段字节；不跨版本。 */
  assembleBytes(versionId) {
    const version = this.versions.get(versionId);
    if (!version) throw new Error(`未知版本：${versionId}`);
    if (version.total === null) throw new Error(`版本 ${versionId} 缺少总段数`);
    if (version.chunks.size !== version.total) {
      const missing = [];
      for (let i = 0; i < version.total; i += 1) if (!version.chunks.has(i)) missing.push(i);
      throw new Error(`版本 ${versionId} 尚未拼回，缺段：${missing.join(',')}`);
    }
    let totalLen = 0;
    for (let i = 0; i < version.total; i += 1) totalLen += version.chunks.get(i).len;
    const out = new Uint8Array(totalLen);
    let offset = 0;
    for (let i = 0; i < version.total; i += 1) {
      const chunk = version.chunks.get(i);
      out.set(chunk.data, offset);
      offset += chunk.data.length;
    }
    return out;
  }

  assembleText(versionId) {
    return decodeBytes(this.assembleBytes(versionId));
  }

  /** 版本隔离核验：每个版本独立的段键与字节统计。 */
  namespaceReport() {
    return this.versionIds().map((versionId) => ({
      versionId,
      total: this.versions.get(versionId).total,
      chunkIndices: [...this.versions.get(versionId).chunks.keys()].sort((a, b) => a - b),
      uniqueBodyBytes: this.uniqueBodyBytes(versionId),
    }));
  }
}
