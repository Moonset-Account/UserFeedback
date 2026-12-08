/**
 * 块缓存策略。所有策略实现同一接口：
 *
 *   const { bytes, status } = await cache.load(coord, version);
 *   cache.stats -> { requests, hits, misses, coalesced, fetches, bytesFromSource }
 *   cache.reset()
 *
 * 关键修复（VersionedTileCache）：缓存键是 (坐标, 版本) 的组合。
 * 地图放大/横移/缩回过程中，同一坐标的新旧底图版本会交替出现；
 * 两个版本的 64 字节内容必须各自保留、互不覆盖，于是整个过程从图源
 * 取回的字节数恰好等于“不重复的 (坐标, 版本) 总字节数”。
 */

import { tileKey, coordKey } from './tiles.js';

const EMPTY_STATS = () => ({
  requests: 0,
  hits: 0, // 已缓存且直接命中
  misses: 0, // 未缓存、由本次调用发起图源取回
  coalesced: 0, // 同一键已有进行中的取回，合并等待
  fetches: 0, // 实际调用图源的次数
  bytesFromSource: 0, // 实际从图源取回的字节总数
});

/**
 * 修复版：按 (坐标, 版本) 内容寻址缓存。
 * 同一键的并发请求合并为一次图源取回（in-flight dedupe）。
 */
export class VersionedTileCache {
  constructor(source, { name = 'versioned' } = {}) {
    this.source = source;
    this.name = name;
    this._entries = new Map(); // tileKey -> { bytes, coord, version }
    this._inflight = new Map(); // tileKey -> Promise<Uint8Array>
    this.stats = EMPTY_STATS();
  }

  reset() {
    this._entries.clear();
    this._inflight.clear();
    this.stats = EMPTY_STATS();
  }

  size() {
    return this._entries.size;
  }

  has(coord, version) {
    return this._entries.has(tileKey(coord, version));
  }

  getCachedBytes(coord, version) {
    return this._entries.get(tileKey(coord, version))?.bytes ?? null;
  }

  async load(coord, version) {
    this.stats.requests += 1;
    const key = tileKey(coord, version);

    const cached = this._entries.get(key);
    if (cached) {
      this.stats.hits += 1;
      return { bytes: cached.bytes, status: 'hit', key };
    }

    const inflight = this._inflight.get(key);
    if (inflight) {
      this.stats.coalesced += 1;
      const bytes = await inflight;
      return { bytes, status: 'coalesced', key };
    }

    this.stats.misses += 1;
    const promise = (async () => {
      const bytes = await this.source.fetchTile(coord, version);
      // 只在图源成功返回后落缓存；失败不污染缓存，也不计入字节。
      this._entries.set(key, { bytes, coord: { x: coord.x, y: coord.y }, version });
      this.stats.fetches += 1;
      this.stats.bytesFromSource += bytes.byteLength;
      return bytes;
    })();

    this._inflight.set(key, promise);
    try {
      const bytes = await promise;
      return { bytes, status: 'miss', key };
    } finally {
      this._inflight.delete(key);
    }
  }

  /** 当前保留的全部缓存字节数（应等于不重复 (坐标,版本) 总字节数）。 */
  cachedBytes() {
    let total = 0;
    for (const entry of this._entries.values()) total += entry.bytes.byteLength;
    return total;
  }
}

/**
 * 题面“当前样本”的缺陷实现：只按坐标缓存一个槽位。
 * 中间轮某坐标换成新版本时，新内容覆盖旧内容；第三轮该坐标切回旧版本时
 * 缓存里已是新版本，只能再次向图源取回旧块 —— 画面始终正确，但重复取数。
 *
 * 32 块样本计数：第1轮 32 次 + 第2轮 8 次新版本 + 第3轮 8 次旧版本重取
 * = 48 块 × 64 字节 = 3072 字节（题面现象）。
 */
export class CoordinateOnlyCache {
  constructor(source, { name = 'coordinate-only' } = {}) {
    this.source = source;
    this.name = name;
    this._slots = new Map(); // coordKey -> { version, bytes }
    this.stats = EMPTY_STATS();
  }

  reset() {
    this._slots.clear();
    this.stats = EMPTY_STATS();
  }

  size() {
    return this._slots.size;
  }

  async load(coord, version) {
    this.stats.requests += 1;
    const ck = coordKey(coord);
    const slot = this._slots.get(ck);

    if (slot && slot.version === version) {
      this.stats.hits += 1;
      return { bytes: slot.bytes, status: 'hit', key: `${ck}@v${version}` };
    }

    // 缺失，或同坐标但版本已交替：都向图源取回并覆盖唯一槽位。
    this.stats.misses += 1;
    const bytes = await this.source.fetchTile(coord, version);
    this._slots.set(ck, { version, bytes });
    this.stats.fetches += 1;
    this.stats.bytesFromSource += bytes.byteLength;
    return {
      bytes,
      status: slot ? 'version-refetch' : 'miss',
      key: `${ck}@v${version}`,
    };
  }

  cachedBytes() {
    let total = 0;
    for (const slot of this._slots.values()) total += slot.bytes.byteLength;
    return total;
  }
}

/** 对照组：无缓存，每次显示都从图源取回。 */
export class NoCacheCache {
  constructor(source, { name = 'no-cache' } = {}) {
    this.source = source;
    this.name = name;
    this.stats = EMPTY_STATS();
  }

  reset() {
    this.stats = EMPTY_STATS();
  }

  size() {
    return 0;
  }

  async load(coord, version) {
    this.stats.requests += 1;
    this.stats.misses += 1;
    const bytes = await this.source.fetchTile(coord, version);
    this.stats.fetches += 1;
    this.stats.bytesFromSource += bytes.byteLength;
    return { bytes, status: 'fetch', key: tileKey(coord, version) };
  }

  cachedBytes() {
    return 0;
  }
}

export const STRATEGIES = {
  versioned: {
    id: 'versioned',
    label: '按 (坐标, 版本) 去重缓存（修复）',
    create: (source) => new VersionedTileCache(source),
  },
  'coordinate-only': {
    id: 'coordinate-only',
    label: '仅按坐标单槽缓存（题面现状，复现 3072）',
    create: (source) => new CoordinateOnlyCache(source),
  },
  'no-cache': {
    id: 'no-cache',
    label: '无缓存（对照）',
    create: (source) => new NoCacheCache(source),
  },
};

export function createCache(strategyId, source) {
  const def = STRATEGIES[strategyId];
  if (!def) throw new Error(`未知缓存策略：${strategyId}`);
  return def.create(source);
}
