// localStorage 持有登记后端：可在 pagehide/unload 中同步写入，
// 保证关闭页面的摘除动作在页面终止前落盘。
const HOLDER_KEY = 'diag.holder-registry.v1';

export class LocalRegistryBackend {
  constructor(storage = globalThis.localStorage, key = HOLDER_KEY) {
    this.storage = storage;
    this.key = key;
  }

  read() {
    try {
      const raw = this.storage.getItem(this.key);
      return raw ? JSON.parse(raw) : { holders: {} };
    } catch {
      return { holders: {} };
    }
  }

  write(state) {
    this.storage.setItem(this.key, JSON.stringify(state));
  }

  // 测试/演示页重置环境使用。
  reset() {
    this.storage.removeItem(this.key);
  }
}

// 供测试页一键清空全部持久状态（同源）。
export async function resetAllPersistentState(storageAdapter, registryBackend) {
  await storageAdapter.clearStore('resources');
  await storageAdapter.clearStore('units');
  registryBackend.reset();
}
