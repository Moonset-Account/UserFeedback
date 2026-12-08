// 内存适配器：Node 测试与逻辑演练使用，接口与浏览器 IndexedDB/localStorage 适配器一致。
// 所有读取均返回深拷贝，模拟结构化克隆，杜绝跨调用的引用污染。
import { clone } from '../core/util.js';

export class MemoryStorageAdapter {
  constructor() {
    this._stores = new Map();
  }

  _store(name) {
    if (!this._stores.has(name)) this._stores.set(name, new Map());
    return this._stores.get(name);
  }

  async get(store, key) {
    const value = this._store(store).get(key);
    return value === undefined ? undefined : clone(value);
  }

  async put(store, key, value) {
    this._store(store).set(key, clone(value));
  }

  async delete(store, key) {
    return this._store(store).delete(key);
  }

  async keys(store) {
    return Array.from(this._store(store).keys()).sort();
  }

  async count(store) {
    return this._store(store).size;
  }

  async clearStore(store) {
    this._store(store).clear();
  }

  async snapshot(store) {
    const out = {};
    for (const [key, value] of this._store(store).entries()) out[key] = clone(value);
    return out;
  }
}

export class MemoryRegistryBackend {
  constructor(initial = { holders: {} }) {
    this._state = clone(initial);
  }

  read() {
    return clone(this._state);
  }

  write(state) {
    this._state = clone(state);
  }
}
