/*
 * 基于 IndexedDB 的本地持久化后端：
 *   blobStore    —— key: 哈希 hex，value: Uint8Array（内容寻址，天然去重）
 *   versionStore —— key: 固定 'all'，value: 版本记录数组（只含哈希引用）
 * 全部数据仅保存在浏览器本机，不发起任何网络请求。
 */

const DB_NAME = 'feedback-cas-draft-db';
const DB_VERSION = 1;
const BLOB_STORE = 'blobStore';
const VERSION_STORE = 'versionStore';
const VERSION_KEY = 'all';

function openDB() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(BLOB_STORE)) {
        db.createObjectStore(BLOB_STORE);
      }
      if (!db.objectStoreNames.contains(VERSION_STORE)) {
        db.createObjectStore(VERSION_STORE);
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

function txRequest(request) {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

export class IDBCAS {
  constructor(db) {
    this.db = db;
  }

  static async create() {
    return new IDBCAS(await openDB());
  }

  async get(hash) {
    const tx = this.db.transaction(BLOB_STORE, 'readonly');
    const value = await txRequest(tx.objectStore(BLOB_STORE).get(hash));
    return value === undefined ? null : value;
  }

  async put(hash, data) {
    if (await this.has(hash)) return [hash, false];
    const tx = this.db.transaction(BLOB_STORE, 'readwrite');
    await txRequest(tx.objectStore(BLOB_STORE).put(data, hash));
    return [hash, true];
  }

  async has(hash) {
    const tx = this.db.transaction(BLOB_STORE, 'readonly');
    const count = await txRequest(tx.objectStore(BLOB_STORE).count(hash));
    return count > 0;
  }

  async keys() {
    const tx = this.db.transaction(BLOB_STORE, 'readonly');
    return txRequest(tx.objectStore(BLOB_STORE).getAllKeys());
  }

  async size() {
    const tx = this.db.transaction(BLOB_STORE, 'readonly');
    return txRequest(tx.objectStore(BLOB_STORE).count());
  }

  async totalBytes() {
    const tx = this.db.transaction(BLOB_STORE, 'readonly');
    const all = await txRequest(tx.objectStore(BLOB_STORE).getAll());
    let total = 0;
    for (const value of all) total += value.byteLength;
    return total;
  }

  async clear() {
    const tx = this.db.transaction(BLOB_STORE, 'readwrite');
    await txRequest(tx.objectStore(BLOB_STORE).clear());
  }
}

export class IDBVersionBackend {
  constructor(db) {
    this.db = db;
  }

  async getVersions() {
    const tx = this.db.transaction(VERSION_STORE, 'readonly');
    const value = await txRequest(tx.objectStore(VERSION_STORE).get(VERSION_KEY));
    return Array.isArray(value) ? value : [];
  }

  async setVersions(list) {
    const tx = this.db.transaction(VERSION_STORE, 'readwrite');
    await txRequest(tx.objectStore(VERSION_STORE).put(list, VERSION_KEY));
  }
}
