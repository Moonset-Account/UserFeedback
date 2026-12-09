/**
 * layout.js —— 题面常量与试听点/簇布局的唯一事实来源。
 *
 * 题面约束（见 PROBLEM.md，原文照录）：
 *  - 每个试听点需要 WINDOW_BYTES = 384 字节原始采样；
 *  - 同簇相邻试听点起点只隔 STEP_BYTES = 96 字节（窗口大幅重叠）；
 *  - 32 个试听点分成 CLUSTER_COUNT = 4 簇，簇间是不供试听的长间隔；
 *  - 簇长度不齐：默认簇长 [4, 6, 8, 14]，合计 32，且四个长度互不相同；
 *  - 四簇实际覆盖字节总数恒为 4224（与簇长如何分配无关）：
 *      单簇 n 点覆盖跨度 = 384 + 96*(n-1) = 96n + 288
 *      四簇合计         = 96*32 + 4*288 = 4224。
 */

export const WINDOW_BYTES = 384;
export const STEP_BYTES = 96;
/** 簇间“不供试听的长间隔”，远大于相邻起点间距 96。 */
export const CLUSTER_GAP_BYTES = 8192;
/** 默认簇长度：不齐（4/6/8/14），合计 32。 */
export const CLUSTER_SIZES = [4, 6, 8, 14];
export const CLUSTER_COUNT = 4;
export const POINT_COUNT = 32;

/** 合成原始采样格式：8 kHz、单声道、16-bit 小端 PCM（384 字节 = 192 个采样 = 24 ms）。 */
export const SAMPLE_RATE = 8000;
export const BYTES_PER_SAMPLE = 2;

/** 朴素（不合并）传输量：每个试听点各读 384 字节。 */
export function naiveTrafficBytes(pointCount = POINT_COUNT, windowBytes = WINDOW_BYTES) {
  return pointCount * windowBytes;
}

/** 单个簇（n 个点、起点等距 STEP）的并集覆盖跨度（半开区间 [firstStart, lastEnd)）。 */
export function clusterSpanBytes(size, windowBytes = WINDOW_BYTES, stepBytes = STEP_BYTES) {
  if (!Number.isInteger(size) || size < 1) {
    throw new RangeError(`cluster size must be a positive integer, got ${size}`);
  }
  return windowBytes + stepBytes * (size - 1);
}

/** 若干簇的实际覆盖字节总数（簇间间隔不计入）。 */
export function coveredBytesForSizes(sizes, windowBytes = WINDOW_BYTES, stepBytes = STEP_BYTES) {
  return sizes.reduce((sum, n) => sum + clusterSpanBytes(n, windowBytes, stepBytes), 0);
}

/**
 * 构造一份完整布局：返回簇列表与按试听顺序（seq 0..N-1）排列的点列表。
 * 偏移量均为相对原始采样缓冲区起点的字节偏移；所有起点均为 96 的倍数，
 * 因而也是 2 字节对齐的，可直接按 Int16 解析。
 */
export function buildLayout(options = {}) {
  const sizes = options.sizes ?? CLUSTER_SIZES;
  const windowBytes = options.windowBytes ?? WINDOW_BYTES;
  const stepBytes = options.stepBytes ?? STEP_BYTES;
  const gapBytes = options.gapBytes ?? CLUSTER_GAP_BYTES;

  if (!Array.isArray(sizes) || sizes.length === 0) {
    throw new RangeError('sizes must be a non-empty array');
  }
  if (gapBytes < 0) throw new RangeError('gapBytes must be >= 0');

  const clusters = [];
  const points = [];
  let cursor = 0;
  let seq = 0;

  for (let c = 0; c < sizes.length; c += 1) {
    const size = sizes[c];
    const start = cursor;
    const spanBytes = clusterSpanBytes(size, windowBytes, stepBytes);
    const end = start + spanBytes;
    const cluster = {
      id: `c${c}`,
      index: c,
      size,
      start,
      end,
      spanBytes,
      firstSeq: seq,
      lastSeq: seq + size - 1,
    };
    clusters.push(cluster);

    for (let j = 0; j < size; j += 1) {
      const pointStart = start + j * stepBytes;
      points.push({
        seq,
        id: `p${String(seq).padStart(2, '0')}`,
        cluster: c,
        indexInCluster: j,
        start: pointStart,
        end: pointStart + windowBytes,
      });
      seq += 1;
    }

    // 簇后留出长间隔；最后一簇之后不留尾部空隙。
    cursor = end + gapBytes;
  }

  const lastCluster = clusters[clusters.length - 1];
  return {
    sizes: [...sizes],
    windowBytes,
    stepBytes,
    gapBytes,
    sampleRate: SAMPLE_RATE,
    bytesPerSample: BYTES_PER_SAMPLE,
    clusters,
    points,
    pointCount: points.length,
    clusterCount: clusters.length,
    coveredBytes: clusters.reduce((sum, c) => sum + c.spanBytes, 0),
    totalBytes: lastCluster.end,
    naiveBytes: points.length * windowBytes,
  };
}

/** 确定性伪随机数生成器（mulberry32），保证“随机打乱”可复现、测试不 flaky。 */
export function mulberry32(seed) {
  let a = seed >>> 0;
  return function next() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** 返回确定性打乱后的新数组（不修改入参）。 */
export function seededShuffle(items, seed = 20261209) {
  const out = [...items];
  const rand = mulberry32(seed);
  for (let i = out.length - 1; i > 0; i -= 1) {
    const j = Math.floor(rand() * (i + 1));
    [out[i], out[j]] = [out[j], out[i]];
  }
  return out;
}

/** 把任意正整数 n 拆成 k 个尽量不齐但之和为 n 的正整数（测试用）。 */
export function unevenPartition(total, count) {
  if (count < 1 || total < count) throw new RangeError('cannot partition');
  // 前 count-1 份取递增的小值，最后一份兜底，保证长度不齐且总和正确。
  const parts = [];
  let remaining = total;
  for (let i = 0; i < count - 1; i += 1) {
    const value = 1 + i * 2; // 1, 3, 5, ... 天然不齐
    parts.push(value);
    remaining -= value;
  }
  parts.push(remaining);
  return parts;
}
