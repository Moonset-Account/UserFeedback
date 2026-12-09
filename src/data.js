// 合成输入：序号 + 4096 字节正文，全部本地确定性生成，无任何外部数据。

export const CHUNK_SIZE = 4096;
export const MIN_TOTAL = 24;
export const MAX_TOTAL = 37;

/** 确定性 PRNG（mulberry32），保证演示与测试可复现。 */
export function mulberry32(seed) {
  let a = seed >>> 0;
  return function rng() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** 由序号与种子确定性生成一块 4096 字节正文。 */
export function makeChunk(seq, seed = 1) {
  const payload = new Uint8Array(CHUNK_SIZE);
  let s = (Math.imul(seq, 2654435761) ^ Math.imul(seed, 40503)) >>> 0;
  for (let i = 0; i < CHUNK_SIZE; i++) {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    payload[i] = (s ^ Math.imul(i + 1, 2246822519)) >>> 0 & 0xff;
  }
  return { seq, payload };
}

/**
 * 生成一批 1..total 的图块。
 * 来源交付顺序故意打乱（来源只保证“提供序号和正文”，不保证顺序），
 * 重组端必须依靠序号恢复原顺序。
 */
export function makeBatch(total, seed = 1) {
  if (!Number.isInteger(total) || total < MIN_TOTAL || total > MAX_TOTAL) {
    throw new RangeError(`total 必须在 ${MIN_TOTAL}..${MAX_TOTAL} 之间，收到: ${total}`);
  }
  const batch = Array.from({ length: total }, (_, i) => makeChunk(i + 1, seed));
  const rng = mulberry32(seed ^ 0x9e3779b9);
  for (let i = batch.length - 1; i > 0; i--) {
    const j = Math.floor(rng() * (i + 1));
    [batch[i], batch[j]] = [batch[j], batch[i]];
  }
  return batch;
}

/** FNV-1a 32 位校验和，用于核验重组字节与来源完全一致。 */
export function fnv1a(bytes) {
  let h = 0x811c9dc5;
  for (let i = 0; i < bytes.length; i++) {
    h ^= bytes[i];
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h.toString(16).padStart(8, '0');
}
