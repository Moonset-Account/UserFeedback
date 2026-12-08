// 浏览器 IndexedDB 适配器：接口与 MemoryStorageAdapter 完全一致。
// 数据库与对象仓库均为本源私有，无任何跨源/网络参与。
import {
  STORE_RESOURCES,
  STORE_UNITS,
} from '../core/cache.js';

const DB_NAME = 'diag-persistent-cache-v1';
const DB_VERSION = 1;

export class IDBStorageAdapter {
  constructor(dbName = DB_NAME) {
    this.dbName = dbName;
    this._dbPromise = null;
  }

  _open() {
    if (this._dbPromise) return this._dbPromise;
    this._dbPromise = new Promise((resolve, reject) => {
      const request = indexedDB.open(this.dbName, DB_VERSION);
      request.onupgradeneeded = () => {
        const db = request.result;
        for (const storeName of [STORE_RESOURCES, STORE_UNITS]) {
          if (!db.objectStoreNames.contains(storeName)) {
            db.createObjectStore(storeName);
          }
        }
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    return this._dbPromise;
  }

  _tx(store, mode, worker) {
    return this._open().then(
      (db) =>
        new Promise((resolve, reject) => {
          const tx = db.transaction(store, mode);
          const request = worker(tx.objectStore(store));
          request.onsuccess = () => {
            tx.oncomplete = () => resolve(request.result);
          };
          request.onerror = () => reject(request.error);
          tx.onerror = () => reject(tx.error);
        })
    );
  }

  get(store, key) {
    return this._tx(store, 'readonly', (objectStore) => objectStore.get(key));
  }

  put(store, key, value) {
    return this._tx(store, 'readwrite', (objectStore) =>
      objectStore.put(value, key)
    );
  }

  delete(store, key) {
    return this._tx(store, 'readwrite', (objectStore) =>
      objectStore.delete(key)
    );
  }

  keys(store) {
    return this._tx(store, 'readonly', (objectStore) => objectStore.getAllKeys());
  }

  count(store) {
    return this._tx(store, 'readonly', (objectStore) => objectStore.count());
  }

  clearStore(store) {
    return this._tx(store, 'readwrite', (objectStore) => objectStore.clear());
  }

  snapshot(store) {
    return this._tx(store, 'readonly', (objectStore) => objectStore.getAll());
  }
}
