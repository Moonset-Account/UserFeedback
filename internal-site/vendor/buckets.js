// 纯本地模块：10 毫秒时间格（busy bucket）与规范化字节输出。
// 公开火焰图只允许暴露“某个 10ms 格是否繁忙”，采样次数属于内部资料，
// 因此本模块的输出结构里没有任何计数字段。

export const BUCKET_SIZE_MS = 10;

/**
 * 单个时间戳所属的时间格编号：floor(t / 10)。
 * t 必须是有限、非负的数值；非整数按毫秒小数向下取整处理。
 * @param {number} timeMs
 * @returns {number}
 */
export function bucketOf(timeMs) {
  if (typeof timeMs !== 'number' || !Number.isFinite(timeMs) || timeMs < 0) {
    throw new Error(`非法时间戳: ${String(timeMs)}`);
  }
  return Math.floor(timeMs / BUCKET_SIZE_MS);
}

/**
 * 半开区间 [startMs, endMs) 覆盖到的全部时间格（升序、去重）。
 * 例如 [10, 30) -> [1, 2]；[10, 25) -> [1, 2]；[0, 10) -> [0]。
 * @param {number} startMs
 * @param {number} endMs
 * @returns {number[]}
 */
export function bucketsForInterval(startMs, endMs) {
  if (typeof startMs !== 'number' || typeof endMs !== 'number' ||
      !Number.isFinite(startMs) || !Number.isFinite(endMs)) {
    throw new Error('区间端点必须是有限数值');
  }
  if (startMs < 0 || endMs <= startMs) {
    throw new Error(`非法半开区间: [${startMs}, ${endMs})`);
  }
  const first = bucketOf(startMs);
  // 半开右端点 endMs 不属于区间：若它恰好落在格边界上，最后一格是它的前一格；
  // 否则与 endMs 同格的时间戳仍然属于区间。
  const endBucket = bucketOf(endMs);
  const last = endMs === endBucket * BUCKET_SIZE_MS ? endBucket - 1 : endBucket;
  const out = [];
  for (let b = first; b <= last; b += 1) out.push(b);
  return out;
}

/**
 * 公开导出的白名单结构。键名固定、顺序固定：
 * 只含 schema、bucketSizeMs、busyBuckets（升序整数数组）。
 * 采样数、版本名、源稿行、函数名等内部资料一律不进入公开结构。
 */
export function publicExportObject(busyBuckets) {
  const uniqueSorted = [...new Set(busyBuckets)]
    .filter((b) => Number.isInteger(b) && b >= 0)
    .sort((a, b) => a - b);
  return {
    schema: 'busy-buckets/v1',
    bucketSizeMs: BUCKET_SIZE_MS,
    busyBuckets: uniqueSorted,
  };
}

/**
 * 规范化为字节（Uint8Array，UTF-8）。
 * 无论报告如何拆分、乱序到达，只要繁忙格集合相同，输出字节就完全一致。
 * @returns {Uint8Array}
 */
export function canonicalPublicBytes(busyBuckets) {
  const obj = publicExportObject(busyBuckets);
  const text = JSON.stringify(obj);
  if (typeof TextEncoder !== 'undefined') {
    return new TextEncoder().encode(text);
  }
  // Node 兜底路径
  return Uint8Array.from(Buffer.from(text, 'utf8'));
}

/** 字节数组的十六进制摘要前缀（纯本地、无哈希依赖时用于可读比对）。 */
export function bytesLabel(bytes) {
  return Array.from(bytes)
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('');
}
