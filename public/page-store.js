// 图卷取字节的核心：按整页独立请求、并发去重、代际隔离、结果按原请求序排列。
// 该文件只依赖 page-bytes.js 的校验函数，便于在 Node 测试与浏览器中复用。

export const PAGE_SIZE = 1024;

export class StaleVolumeError extends Error {
  constructor(message = '图卷已切换，旧的取字节结果作废') {
    super(message);
    this.name = 'StaleVolumeError';
    this.code = 'STALE_VOLUME';
  }
}

export class RequestRangeError extends Error {
  constructor(message) {
    super(message);
    this.name = 'RequestRangeError';
    this.code = 'BAD_RANGE';
  }
}

function assertRange(start, end) {
  if (!Number.isInteger(start) || !Number.isInteger(end)) {
    throw new RequestRangeError('字节区间必须是整数');
  }
  if (start < 0 || end <= start) {
    throw new RequestRangeError(`字节区间无效：[${start},${end})`);
  }
}

function pageListFor(start, end) {
  const first = Math.floor(start / PAGE_SIZE);
  const last = Math.ceil(end / PAGE_SIZE);
  const pages = [];
  for (let p = first; p < last; p += 1) pages.push(p);
  return pages;
}

function spliceRange(pages, start, end) {
  const out = new Uint8Array(end - start);
  for (const { pageNo, bytes } of pages) {
    const pageStart = pageNo * PAGE_SIZE;
    const from = Math.max(start, pageStart);
    const to = Math.min(end, pageStart + PAGE_SIZE);
    out.set(bytes.subarray(from - pageStart, to - pageStart), from - start);
  }
  return out;
}

/**
 * PageStore 只负责“取字节”。展示层需要的三处视图各自调用 read()。
 *
 * @param {(pageNo:number, signal:AbortSignal)=>Promise<Uint8Array>} fetchPage
 *        返回指定页号的整页字节（1024 字节）。由调用方决定走 HTTP 还是内存。
 * @param {(event:string, detail:any)=>void} [onEvent] 观测钩子。
 * @param {number} [pageSize]
 */
export class PageStore {
  constructor({ fetchPage, onEvent = () => {}, pageSize = PAGE_SIZE, verifyPage = null }) {
    if (typeof fetchPage !== 'function') throw new TypeError('fetchPage 必须是函数');
    if (!Number.isInteger(pageSize) || pageSize <= 0) throw new TypeError('pageSize 必须是正整数');
    this.pageSize = pageSize;
    this.fetchPage = fetchPage;
    this.verifyPage = verifyPage;
    this.onEvent = onEvent;

    this.volumeId = null;
    this.generation = 0;
    this.cache = new Map(); // pageNo -> Uint8Array（本代独有）
    this.inflight = new Map(); // pageNo -> Promise<Uint8Array>
    this.controller = null;
    this.requestSeq = 0; // 原请求序：无论网络先后，始终递增分配
    this.settledSeq = 0; // 完成序，仅用于观测
    this.stats = this.blankStats();
    this.log = [];
  }

  blankStats() {
    return {
      volumeId: null,
      generation: 0,
      networkFetches: 0,
      networkBodyBytes: 0, // 本代真正从远端收到的正文总字节（按页去重后）
      duplicateJoins: 0, // 命中在途请求而无需再发网络的次数
      cacheHits: 0,
      reads: 0,
    };
  }

  get isOpen() {
    return this.generation > 0;
  }

  /** 打开（或重新打开）一卷：递增代际编号，旧缓存、旧在途请求全部隔离。 */
  open(volumeId) {
    if (typeof volumeId !== 'string' || volumeId.length === 0) {
      throw new TypeError('卷号不能为空');
    }
    if (this.controller) this.controller.abort();
    this.controller = new AbortController();
    this.generation += 1;
    this.volumeId = volumeId;
    this.cache = new Map();
    this.inflight = new Map();
    this.requestSeq = 0;
    this.settledSeq = 0;
    this.stats = this.blankStats();
    this.stats.volumeId = volumeId;
    this.stats.generation = this.generation;
    this.emit('volume-open', { volumeId, generation: this.generation });
    return this.generation;
  }

  emit(type, detail) {
    const record = { type, at: Date.now(), detail };
    this.log.push(record);
    if (this.log.length > 2000) this.log.splice(0, this.log.length - 2000);
    try {
      this.onEvent(type, detail, record);
    } catch {
      /* 观测钩子失败不能影响主流程 */
    }
  }

  /** 兼容旧名：卷对象上常见的“打开图卷”语义。 */
  switchVolume(volumeId) {
    return this.open(volumeId);
  }

  /**
   * 读取 [start, end) 的源字节。
   * 结果永远包含请求时的代际与请求序号，调用方可据此按原请求序展示。
   */
  async read(start, end, label = '') {
    if (!this.isOpen) throw new StaleVolumeError('尚未打开任何图卷');
    assertRange(start, end);

    const generation = this.generation;
    const volumeId = this.volumeId;
    const requestIndex = this.requestSeq;
    this.requestSeq += 1;
    this.stats.reads += 1;
    const pages = pageListFor(start, end);
    const startedAt = performanceNow();
    this.emit('read-start', { requestIndex, label, volumeId, generation, start, end, pages });

    let resolvedPages;
    try {
      resolvedPages = await Promise.all(
        pages.map((pageNo) => this.pageFor(generation, volumeId, pageNo)),
      );
    } catch (error) {
      if (generation !== this.generation || volumeId !== this.volumeId) {
        throw new StaleVolumeError(`请求 ${requestIndex} 属于已切换的卷 ${volumeId}`);
      }
      throw error;
    }

    // 关键：换卷后无论旧响应多完整，都不得继续使用。
    if (generation !== this.generation || volumeId !== this.volumeId) {
      throw new StaleVolumeError(`请求 ${requestIndex} 属于已切换的卷 ${volumeId}`);
    }

    const bytes = spliceRange(
      resolvedPages.map((bytes, i) => ({ pageNo: pages[i], bytes })),
      start,
      end,
    );
    const settledIndex = this.settledSeq;
    this.settledSeq += 1;
    const durationMs = performanceNow() - startedAt;
    const result = {
      requestIndex,
      settledIndex,
      label,
      volumeId,
      generation,
      start,
      end,
      pages,
      bytes,
      durationMs,
    };
    this.emit('read-resolved', result);
    return result;
  }

  async pageFor(generation, volumeId, pageNo) {
    if (!this.isCurrent(generation, volumeId)) throw new StaleVolumeError();

    const cached = this.cache.get(pageNo);
    if (cached) {
      this.stats.cacheHits += 1;
      this.emit('page-cache-hit', { volumeId, generation, pageNo });
      return cached;
    }
    const pending = this.inflight.get(pageNo);
    if (pending) {
      this.stats.duplicateJoins += 1;
      this.emit('page-join-inflight', { volumeId, generation, pageNo });
      return pending;
    }

    const signal = this.controller ? this.controller.signal : undefined;
    const task = (async () => {
      this.emit('page-fetch-start', { volumeId, generation, pageNo });
      const fetchStarted = performanceNow();
      const raw = await this.fetchPage(pageNo, signal);
      const durationMs = performanceNow() - fetchStarted;
      if (!(raw instanceof Uint8Array)) throw new TypeError(`第 ${pageNo} 页不是字节序列`);
      if (raw.byteLength !== this.pageSize) {
        throw new Error(`第 ${pageNo} 页长度应为 ${this.pageSize}，实际 ${raw.byteLength}`);
      }
      if (this.verifyPage) {
        const check = this.verifyPage(raw, { volumeId, pageNo });
        if (!check.ok) throw new Error(`第 ${pageNo} 页校验失败：${check.reason}`);
      }
      if (!this.isCurrent(generation, volumeId)) throw new StaleVolumeError();
      const copy = raw.slice();
      this.cache.set(pageNo, copy);
      this.stats.networkFetches += 1;
      this.stats.networkBodyBytes += copy.byteLength;
      this.emit('page-fetch-end', {
        volumeId, generation, pageNo, bytes: copy.byteLength, durationMs,
      });
      return copy;
    })();

    this.inflight.set(pageNo, task);
    try {
      return await task;
    } finally {
      if (this.inflight.get(pageNo) === task) this.inflight.delete(pageNo);
    }
  }

  isCurrent(generation, volumeId) {
    return this.generation === generation && this.volumeId === volumeId;
  }

  /** 当前缓存里已就绪的页号集合（展示用）。 */
  cachedPages() {
    return Array.from(this.cache.keys()).sort((a, b) => a - b);
  }
}

function performanceNow() {
  if (typeof performance !== 'undefined' && typeof performance.now === 'function') {
    return performance.now();
  }
  return Number(process.hrtime.bigint() / BigInt(1000)) / 1000;
}
