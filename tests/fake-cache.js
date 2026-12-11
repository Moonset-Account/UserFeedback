// tests/fake-cache.js
// 极简内存版 CacheStorage / Cache，仅实现 cache-box 编排用到的子集，
// 用于在 Node（无浏览器 Cache API）中跑同一套编排逻辑的真实断言。
// 存储层保存字节快照，使同一键可被重复 match（与平台 Cache 行为一致）。

export class FakeCache {
  constructor(name, ResponseImpl) {
    this.name = name;
    this.ResponseImpl = ResponseImpl;
    /** @type {Map<string, {status:number, headers:Headers, bytes:Uint8Array}>} */
    this.store = new Map();
  }

  static keyOf(request) {
    if (typeof request === 'string') return request;
    if (request && typeof request.url === 'string') return request.url;
    throw new TypeError('FakeCache: 不支持的请求键');
  }

  async put(request, response) {
    const key = FakeCache.keyOf(request);
    const bytes = new Uint8Array(await response.arrayBuffer());
    this.store.set(key, {
      status: response.status,
      headers: new Headers(response.headers),
      bytes,
    });
  }

  async match(request) {
    const key = FakeCache.keyOf(request);
    const saved = this.store.get(key);
    if (!saved) return undefined;
    return new this.ResponseImpl(saved.bytes, {
      status: saved.status,
      headers: new Headers(saved.headers),
    });
  }

  async delete(request) {
    return this.store.delete(FakeCache.keyOf(request));
  }

  async keys() {
    return [...this.store.keys()].map((url) => new Request(url));
  }

  get size() {
    return this.store.size;
  }
}

export class FakeCacheStorage {
  /**
   * @param {object} [options]
   * @param {typeof Response} [options.ResponseImpl]
   */
  constructor(options = {}) {
    this.ResponseImpl = options.ResponseImpl ?? globalThis.Response;
    /** @type {Map<string, FakeCache>} */
    this.cachesByName = new Map();
    /** 记录每一次 delete 调用的目标参数，供“恰好一次”断言。 */
    this.deleteCalls = [];
  }

  async open(name) {
    let cache = this.cachesByName.get(name);
    if (!cache) {
      cache = new FakeCache(name, this.ResponseImpl);
      this.cachesByName.set(name, cache);
    }
    return cache;
  }

  async has(name) {
    return this.cachesByName.has(name);
  }

  async delete(name) {
    this.deleteCalls.push(name);
    return this.cachesByName.delete(name);
  }

  async keys() {
    return [...this.cachesByName.keys()];
  }

  // 测试辅助：模拟平台探针包装。
  spyOnDelete() {
    const original = this.delete.bind(this);
    const calls = [];
    this.delete = async (name) => {
      calls.push(name);
      return original(name);
    };
    return { calls, restore: () => { this.delete = original; } };
  }
}
