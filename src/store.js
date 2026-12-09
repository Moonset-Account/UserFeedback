/*
 * 版本存储：
 *   blobs   —— 内容寻址附件区（CAS），只存唯一字节内容
 *   versions —— 每个保存版本保存有序引用 [{name, hash, size}]，不嵌入字节
 *
 * 解析版本附件时按引用顺序从 CAS 取回字节；引用按哈希指向内容，
 * 所以同名附件换内容、倒序读旧版本都不会串内容。
 */

import { sha256Hex, byteLengthOf } from './storage.js';

export class DraftStore {
  constructor(cas, versionBackend) {
    this.cas = cas;
    this.versions = versionBackend; // 需实现 getVersions / setVersions
  }

  /*
   * 保存一个正文版本。
   * body: 正文字符串
   * attachments: [{ name: string, data: Uint8Array }]，顺序即读取顺序
   * 返回版本记录
   */
  async saveVersion(body, attachments) {
    const refs = [];
    let addedBlobs = 0;
    let addedBytes = 0;

    for (const att of attachments) {
      const data = att.data instanceof Uint8Array ? att.data : new Uint8Array(att.data);
      const hash = await sha256Hex(data);
      const [, isNew] = await this.cas.put(hash, data);
      if (isNew) {
        addedBlobs += 1;
        addedBytes += data.byteLength;
      }
      refs.push({ name: att.name, hash, size: data.byteLength });
    }

    const all = await this.versions.getVersions();
    const record = {
      id: all.length + 1,
      savedAt: Date.now(),
      body,
      attachments: refs,
    };
    all.push(record);
    await this.versions.setVersions(all);
    return { record, addedBlobs, addedBytes };
  }

  async listVersions() {
    return this.versions.getVersions();
  }

  async getVersion(id) {
    const all = await this.versions.getVersions();
    return all.find((v) => v.id === id) || null;
  }

  /* 按版本内引用顺序读出附件内容；reverse=true 时倒序读取 */
  async readAttachments(id, { reverse = false } = {}) {
    const version = await this.getVersion(id);
    if (!version) throw new Error(`版本 ${id} 不存在`);
    const refs = reverse ? [...version.attachments].reverse() : version.attachments;
    const out = [];
    for (const ref of refs) {
      const data = await this.cas.get(ref.hash);
      if (!data) throw new Error(`附件内容缺失：${ref.hash}`);
      // 校验取回内容的哈希确实等于引用哈希，防止内容错配
      const actualHash = await sha256Hex(data);
      if (actualHash !== ref.hash) {
        throw new Error(`附件哈希校验失败：期望 ${ref.hash}，实际 ${actualHash}`);
      }
      out.push({ name: ref.name, hash: ref.hash, size: ref.size, data });
    }
    return out;
  }

  async blobStats() {
    const keys = await this.cas.keys();
    const totalBytes = await this.cas.totalBytes();
    return { uniqueBlobs: keys.length, totalBytes };
  }

  async reset() {
    await this.cas.clear();
    await this.versions.setVersions([]);
  }
}

/* 内存版版本后端（Node 冒烟测试与浏览器无 IDB 回退用） */
export class MemoryVersionBackend {
  constructor() {
    this._versions = [];
  }
  async getVersions() {
    return this._versions;
  }
  async setVersions(list) {
    this._versions = list;
  }
}

/*
 * 朴素方案对照：每个版本把引用到的附件字节各存一份（按版本重复落盘）。
 * 32 个版本 × 每版 2 份 × 256 字节 = 16384 字节（16 KiB）。
 */
export function naiveAttachmentBytes(versions) {
  let total = 0;
  for (const v of versions) {
    for (const ref of v.attachments) total += ref.size;
  }
  return total;
}

export { sha256Hex, byteLengthOf };
