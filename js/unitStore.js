// unitStore.js
// “内部资料按发布单元读取”：每个发布单元（release unit）的原始文本按需惰性载入，
// 载入结果做记忆化，同一单元的多次/并发读取只触发一次真实载入。

import { assertWellFormed } from './unicode.js';

export class UnitLoadError extends Error {
  constructor(unitId, cause) {
    super(`发布单元 ${unitId} 载入失败: ${cause && cause.message ? cause.message : String(cause)}`);
    this.name = 'UnitLoadError';
    this.unitId = unitId;
    if (cause) this.cause = cause;
  }
}

// 统一换行处理：CRLF / CR 归并为 LF，保证行号语义一致。
export function toLines(text) {
  return text.replace(/\r\n?/g, '\n').split('\n');
}

export class UnitStore {
  #providers = new Map();
  #cache = new Map();
  #loadCounts = new Map();

  register(unitId, loader) {
    if (typeof unitId !== 'string' || unitId.length === 0) {
      throw new TypeError('unitId 必须是非空字符串');
    }
    if (typeof loader !== 'function') {
      throw new TypeError('loader 必须是返回字符串或 Promise<string> 的函数');
    }
    this.#providers.set(unitId, loader);
  }

  has(unitId) {
    return this.#providers.has(unitId);
  }

  isLoaded(unitId) {
    return this.#cache.has(unitId);
  }

  // 并发读取同一单元时复用同一个 Promise，最多载入一份。
  async load(unitId) {
    const cached = this.#cache.get(unitId);
    if (cached) return cached;

    const loader = this.#providers.get(unitId);
    if (!loader) {
      throw new UnitLoadError(unitId, new Error('未注册该发布单元'));
    }

    const pending = Promise.resolve()
      .then(() => loader(unitId))
      .then((text) => {
        if (typeof text !== 'string') {
          throw new TypeError('loader 必须返回字符串');
        }
        assertWellFormed(text); // 防御：拒绝含孤立代理项的畸形输入
        return text;
      })
      .catch((err) => {
        // 失败不记忆，允许后续重试，但保留失败计数。
        this.#cache.delete(unitId);
        throw err instanceof UnitLoadError ? err : new UnitLoadError(unitId, err);
      });

    this.#cache.set(unitId, pending);
    this.#loadCounts.set(unitId, (this.#loadCounts.get(unitId) ?? 0) + 1);
    return pending;
  }

  async getLines(unitId) {
    const text = await this.load(unitId);
    return toLines(text);
  }

  loadCount(unitId) {
    return this.#loadCounts.get(unitId) ?? 0;
  }

  totalLoads() {
    let sum = 0;
    for (const n of this.#loadCounts.values()) sum += n;
    return sum;
  }

  reset() {
    this.#cache.clear();
    this.#loadCounts.clear();
  }
}
