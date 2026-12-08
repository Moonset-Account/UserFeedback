// 发布版本键控的“内部定位资料”缓存。
//
// 事故根因（题面）：两代脚本同名 bundle.js，旧管线要么每张错误卡都完整重读一次
// Source Map（32 张卡读 32 次），要么只保留“控制台当前版本”的单例地图，
// 导致迟到记录被挂到当前版本。
//
// 本缓存的不变量：
//   1. 缓存键是诊断记录自身携带的 releaseId（不是文件名，也不是全局当前版本）；
//   2. 每个 releaseId 的定位资料在成功解析后只完整加载一次；
//   3. 同一 releaseId 的并发调用共享同一个 in-flight Promise（交错抵达也只读一次）；
//   4. 加载失败不写入成功缓存，允许后续重试；计数区分“读取尝试”与“成功完整读取”。

import { createSourceMapConsumer } from './source-map.js';

function textByteLength(text) {
  try {
    return new TextEncoder().encode(text).length;
  } catch {
    return text.length;
  }
}

export class LocationMapCache {
  /**
   * @param {object} options
   * @param {(release: object) => Promise<object|string>} options.loadMap
   *        实际读取定位资料的函数（浏览器中为 fetch 相对路径，Node 测试中为 fs 读取）。
   * @param {(event: object) => void} [options.onEvent] 读取/缓存事件回调（供界面日志）。
   */
  constructor({ loadMap, onEvent } = {}) {
    if (typeof loadMap !== 'function') {
      throw new TypeError('LocationMapCache 需要注入 loadMap(release) 函数');
    }
    this._loadMap = loadMap;
    this._onEvent = typeof onEvent === 'function' ? onEvent : () => {};

    /** @type {Map<string, object>} releaseId -> SourceMapConsumer */
    this._consumers = new Map();
    /** @type {Map<string, Promise<object>>} releaseId -> 进行中的加载 */
    this._inflight = new Map();
    /** releaseId -> 发起的读取次数（含失败尝试） */
    this.readAttempts = new Map();
    /** releaseId -> 成功完整读取并解析的次数（正常回放中恒为 1） */
    this.successfulReads = new Map();
    /** releaseId -> 字节数（若 loader 提供），用于数据量展示 */
    this.bytesRead = new Map();
  }

  /**
   * 取得某发布版本的 Source Map 消费者；同版并发调用去重。
   * @param {{ releaseId: string, [key: string]: unknown }} release
   * @returns {Promise<import('./source-map.js').SourceMapConsumer>}
   */
  async get(release) {
    if (!release || typeof release.releaseId !== 'string') {
      throw new TypeError('cache.get 需要带 releaseId 的 release 描述对象');
    }
    const id = release.releaseId;

    const cached = this._consumers.get(id);
    if (cached) return cached;

    const inflight = this._inflight.get(id);
    if (inflight) return inflight;

    const attempt = (this.readAttempts.get(id) ?? 0) + 1;
    this.readAttempts.set(id, attempt);
    this._onEvent({
      type: 'map-read-start',
      releaseId: id,
      attempt,
      mapPath: release.mapPath ?? release.mapUrl ?? null,
    });

    const promise = (async () => {
      const raw = await this._loadMap(release);
      // 字节统计仅用于数据量展示；浏览器与 Node 16 均有 TextEncoder
      if (typeof raw === 'string') {
        this.bytesRead.set(id, textByteLength(raw));
      } else if (raw && typeof raw === 'object' && typeof raw.text === 'string') {
        this.bytesRead.set(id, textByteLength(raw.text));
      }

      const consumer = createSourceMapConsumer(
        typeof raw === 'string' ? raw : (raw?.json ?? raw),
      );
      this._consumers.set(id, consumer);
      this.successfulReads.set(id, (this.successfulReads.get(id) ?? 0) + 1);
      this._onEvent({
        type: 'map-read-done',
        releaseId: id,
        attempt,
        segmentCount: consumer.segmentCount,
        generatedLineCount: consumer.generatedLineCount,
        successfulReads: this.successfulReads.get(id),
      });
      return consumer;
    })();

    this._inflight.set(id, promise);
    try {
      return await promise;
    } catch (err) {
      this._onEvent({ type: 'map-read-error', releaseId: id, attempt, error: String(err?.message ?? err) });
      throw err;
    } finally {
      this._inflight.delete(id);
    }
  }

  has(releaseId) {
    return this._consumers.has(releaseId);
  }

  /** 已成功缓存的版本标识列表（按首次读取顺序）。 */
  cachedReleaseIds() {
    return [...this._consumers.keys()];
  }

  stats() {
    const perRelease = {};
    const ids = new Set([...this.readAttempts.keys(), ...this.successfulReads.keys()]);
    for (const id of ids) {
      perRelease[id] = {
        readAttempts: this.readAttempts.get(id) ?? 0,
        successfulReads: this.successfulReads.get(id) ?? 0,
        cached: this._consumers.has(id),
        bytesRead: this.bytesRead.get(id) ?? 0,
      };
    }
    return {
      perRelease,
      totalReadAttempts: [...this.readAttempts.values()].reduce((a, b) => a + b, 0),
      totalSuccessfulReads: [...this.successfulReads.values()].reduce((a, b) => a + b, 0),
      cachedCount: this._consumers.size,
    };
  }

  reset() {
    this._consumers.clear();
    this._inflight.clear();
    this.readAttempts.clear();
    this.successfulReads.clear();
    this.bytesRead.clear();
  }
}
