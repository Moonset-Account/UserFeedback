/**
 * audition.js —— 相邻试听点重叠窗口的合并读取核心（纯前端可复用，Node 与浏览器同构）。
 *
 * 关键不变量：
 *  1. planReadRanges 只根据“所有窗口覆盖的并集”规划读取区间，与点的传入顺序无关；
 *     重叠（或首尾相接）的窗口合并为一个读取区间，簇间长间隔不会被读入。
 *  2. loadAudition 对每个合并区间只发起一次 reader.readRange；取回后仍为每个试听点
 *     切出各自独立的 windowBytes 片段，并严格按输入 points 的顺序放回 fragments。
 *  3. 统计 reads / bytesTransferred，供“最多四次读取、流量 <= 4224”的核验。
 */

import { WINDOW_BYTES } from './layout.js';

const nowMs = () =>
  typeof globalThis.performance !== 'undefined' && typeof globalThis.performance.now === 'function'
    ? globalThis.performance.now()
    : Date.now();

/**
 * 把若干试听点的 [start, start+windowBytes) 窗口合并为最少的互不相交读取区间。
 *
 * @param {Array<{start:number}>} points 试听点（顺序任意；结果不依赖该顺序）
 * @param {object} [options]
 * @param {number} [options.windowBytes=384] 每个窗口长度
 * @param {boolean} [options.mergeAdjacent=true] 是否合并首尾相接（start === last.end）的区间
 * @returns {Array<{start:number,end:number,bytes:number,memberIndexes:number[]}>}
 *          memberIndexes 是各成员点在“输入 points 数组”中的下标，用于按原顺序切片返回。
 */
export function planReadRanges(points, options = {}) {
  const windowBytes = options.windowBytes ?? WINDOW_BYTES;
  const mergeAdjacent = options.mergeAdjacent ?? true;
  if (!Array.isArray(points)) throw new TypeError('points must be an array');
  if (!Number.isInteger(windowBytes) || windowBytes <= 0) {
    throw new RangeError('windowBytes must be a positive integer');
  }

  // 先保留每个点在输入数组中的原始下标，再按起点排序——规划结果因此与传入顺序无关。
  const intervals = points.map((point, originalIndex) => {
    const start = point.start;
    if (!Number.isInteger(start) || start < 0) {
      throw new RangeError(`point.start must be a non-negative integer (index ${originalIndex})`);
    }
    return { start, end: start + windowBytes, originalIndex };
  });
  intervals.sort((a, b) => a.start - b.start || a.end - b.end || a.originalIndex - b.originalIndex);

  const ranges = [];
  for (const interval of intervals) {
    const last = ranges[ranges.length - 1];
    // 半开区间：重叠时 interval.start < last.end；相接时 == last.end。
    const shouldMerge = last
      ? mergeAdjacent
        ? interval.start <= last.end
        : interval.start < last.end
      : false;
    if (shouldMerge) {
      if (interval.end > last.end) last.end = interval.end;
      last.memberIndexes.push(interval.originalIndex);
    } else {
      ranges.push({
        start: interval.start,
        end: interval.end,
        memberIndexes: [interval.originalIndex],
      });
    }
  }

  return ranges.map((r) => ({
    start: r.start,
    end: r.end,
    bytes: r.end - r.start,
    memberIndexes: r.memberIndexes,
  }));
}

/**
 * 按合并规划执行读取，并把每个试听点的 384 字节片段按输入顺序分别返回。
 *
 * @param {Array} points 试听点数组；fragments[i] 对应 points[i]
 * @param {{readRange:(start:number,end:number)=>Promise<Uint8Array>|Uint8Array}} reader
 * @returns {Promise<{fragments:Uint8Array[], plan:object[], stats:object}>}
 */
export async function loadAudition(points, reader, options = {}) {
  if (!reader || typeof reader.readRange !== 'function') {
    throw new TypeError('reader must implement readRange(start, end)');
  }
  const windowBytes = options.windowBytes ?? WINDOW_BYTES;
  const startedAt = nowMs();
  const plan = planReadRanges(points, options);

  // 每个合并区间一次读取；并发发起但请求总数 = plan.length（本场景为 4）。
  const fetched = await Promise.all(
    plan.map(async (range) => ({ range, data: await reader.readRange(range.start, range.end) })),
  );

  const fragments = new Array(points.length);
  let bytesTransferred = 0;

  for (const { range, data } of fetched) {
    const view = data instanceof Uint8Array ? data : new Uint8Array(data);
    bytesTransferred += view.byteLength;
    for (const originalIndex of range.memberIndexes) {
      const point = points[originalIndex];
      const offsetInRange = point.start - range.start;
      const fragmentEnd = offsetInRange + windowBytes;
      if (offsetInRange < 0 || fragmentEnd > view.byteLength) {
        throw new RangeError(
          `read range [${range.start},${range.end}) cannot contain window of point ` +
            `start=${point.start} (need [${point.start},${point.start + windowBytes}))`,
        );
      }
      // slice() 复制出独立片段：叠在一起的点各自持有自己的 384 字节，互不别名。
      fragments[originalIndex] = view.subarray(offsetInRange, fragmentEnd).slice();
    }
  }

  return {
    fragments,
    plan,
    stats: {
      reads: plan.length,
      plannedBytes: plan.reduce((sum, r) => sum + r.bytes, 0),
      bytesTransferred,
      fragmentCount: fragments.length,
      fragmentBytes: windowBytes,
      elapsedMs: nowMs() - startedAt,
    },
  };
}

/** 内存读取器：后端是一块完整合成缓冲区，计数真实发生的区间读取次数与字节数。 */
export class MemoryRangeReader {
  constructor(source, { label = 'memory' } = {}) {
    if (!(source instanceof Uint8Array)) throw new TypeError('source must be a Uint8Array');
    this.source = source;
    this.label = label;
    this.calls = [];
    this.bytesRead = 0;
  }

  async readRange(start, end) {
    if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end > this.source.length || start >= end) {
      throw new RangeError(`MemoryRangeReader bad range [${start}, ${end}) (buffer ${this.source.length})`);
    }
    this.calls.push({ start, end, bytes: end - start });
    this.bytesRead += end - start;
    return this.source.subarray(start, end).slice();
  }
}

/**
 * HTTP Range 读取器：浏览器中对本地静态服务上的合成 PCM 发 `Range: bytes=start-end`。
 * 每次 readRange 对应一次真实 fetch；记录状态码、Content-Range 与实际响应字节数。
 * 若服务器忽略 Range 返回 200 整文件，则如实按整文件字节计入流量（预算核验会失败而非掩盖）。
 */
export class HttpRangeReader {
  constructor(url, options = {}) {
    this.url = url;
    // 绑定到全局对象：原生 fetch 若以 reader 方法形式调用（this=reader），
    // 在严格的浏览器环境会抛 "Illegal invocation"；Node 的 undici 较宽松，故必须绑定。
    const fetchImpl = options.fetchImpl ?? globalThis.fetch;
    this.fetchImpl = typeof fetchImpl === 'function' ? fetchImpl.bind(globalThis) : fetchImpl;
    this.extraHeaders = options.headers ?? {};
    if (typeof this.fetchImpl !== 'function') {
      throw new TypeError('global fetch is unavailable; pass fetchImpl or use MemoryRangeReader');
    }
    this.calls = [];
    this.bytesTransferred = 0;
    this.statuses = [];
  }

  async readRange(start, end) {
    const rangeHeader = `bytes=${start}-${end - 1}`;
    const response = await this.fetchImpl(this.url, {
      method: 'GET',
      headers: { Range: rangeHeader, ...this.extraHeaders },
    });
    const buffer = new Uint8Array(await response.arrayBuffer());
    this.statuses.push(response.status);
    this.calls.push({
      rangeHeader,
      start,
      end,
      status: response.status,
      contentRange: response.headers.get('content-range'),
      bytes: buffer.byteLength,
    });
    this.bytesTransferred += buffer.byteLength;

    if (response.status === 206) {
      if (buffer.byteLength !== end - start) {
        throw new Error(
          `Range 206 body length ${buffer.byteLength} != requested ${end - start} for ${rangeHeader}`,
        );
      }
      return buffer;
    }
    if (response.status === 200) {
      // 服务器不支持 Range：只能切出所需窗口，但流量统计保留整文件大小。
      return buffer.subarray(start, end).slice();
    }
    throw new Error(`Range read failed: HTTP ${response.status} for ${this.url} (${rangeHeader})`);
  }
}

/**
 * 以指定试听顺序运行一轮，并把结果按布局中的标准 seq（原顺序）对齐返回。
 * order: 'forward' | 'reverse' | 'shuffle'，或直接传入一个点数组。
 * 无论何种顺序，返回的 clips 都按 layout.points 的原顺序排列，可直接逐字节比对。
 */
export async function runAuditionInOrder(layout, order, reader, options = {}) {
  let orderedPoints;
  let orderName;
  if (Array.isArray(order)) {
    orderedPoints = order;
    orderName = options.orderName ?? 'custom';
  } else if (order === 'forward') {
    orderedPoints = layout.points;
    orderName = 'forward';
  } else if (order === 'reverse') {
    orderedPoints = [...layout.points].reverse();
    orderName = 'reverse';
  } else if (order === 'shuffle') {
    const { seededShuffle } = await import('./layout.js');
    orderedPoints = seededShuffle(layout.points, options.seed ?? 20261209);
    orderName = 'shuffle';
  } else {
    throw new RangeError(`unknown order: ${String(order)}`);
  }

  const result = await loadAudition(orderedPoints, reader, options);
  const clipsBySeq = new Map();
  orderedPoints.forEach((point, i) => {
    clipsBySeq.set(point.seq, result.fragments[i]);
  });
  const clips = layout.points.map((point) => {
    const clip = clipsBySeq.get(point.seq);
    if (!clip) throw new Error(`missing fragment for seq ${point.seq}`);
    return clip;
  });

  return { orderName, orderedPoints, clips, ...result };
}
