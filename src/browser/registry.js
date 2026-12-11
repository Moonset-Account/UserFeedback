// 两套独立格式阅读包的注册表。
// 核心规则：
//   - 只有管线识别出第三字节后才 acquire('A'|'B')，不存在“读 A 也等 B 包”的预取；
//   - 同一格式在页面生命周期内只发一次网络请求：内存缓存 + 在途 Promise 去重；
//   - 每次真实 fetch 都写入 ledger，供页面台账与 CDP / 服务端日志三方核对。
// fetchImpl / urls 可注入，便于 Node 单测在无网络条件下验证去重与隔离。

import { PACKAGE_BYTES, parsePackage } from '../shared/protocol.js';

const DEFAULT_URLS = Object.freeze({
  A: 'packages/reader-a.pkg',
  B: 'packages/reader-b.pkg',
});

export class PackageRegistry {
  constructor(options = {}) {
    this.fetchImpl = options.fetchImpl || globalThis.fetch;
    this.urls = options.urls || DEFAULT_URLS;
    this.expectedBytes = options.expectedBytes || PACKAGE_BYTES;
    this.onLedgerChange = options.onLedgerChange || (() => {});
    /** @type {Map<string, object>} 已解析的包缓存 */
    this.cache = new Map();
    /** @type {Map<string, Promise<object>>} 在途请求去重 */
    this.inflight = new Map();
    /** @type {Array<object>} 真实网络请求台账 */
    this.ledger = [];
    this.seq = 0;
  }

  async acquire(kind) {
    if (kind !== 'A' && kind !== 'B') throw new Error(`未知格式: ${kind}`);
    if (this.cache.has(kind)) return this.cache.get(kind);
    if (this.inflight.has(kind)) return this.inflight.get(kind);

    const url = this.urls[kind];
    const entry = {
      seq: ++this.seq,
      kind,
      url,
      status: 'pending',
      bytes: 0,
      expectedBytes: this.expectedBytes[kind],
      requestedAt: Date.now(),
      finishedAt: null,
      error: null,
    };
    this.ledger.push(entry);
    this.onLedgerChange(this.snapshotLedger());

    const request = (async () => {
      let response;
      try {
        response = await this.fetchImpl(url, { cache: 'default' });
      } catch (err) {
        entry.status = 'network-error';
        entry.error = String(err && err.message ? err.message : err);
        entry.finishedAt = Date.now();
        this.onLedgerChange(this.snapshotLedger());
        throw err;
      }
      if (!response || !response.ok) {
        entry.status = 'http-error';
        entry.error = `HTTP ${response ? response.status : 'no-response'}`;
        entry.finishedAt = Date.now();
        this.onLedgerChange(this.snapshotLedger());
        throw new Error(`阅读包 ${kind} 请求失败: ${entry.error}`);
      }
      const buffer = await response.arrayBuffer();
      const bytes = buffer.byteLength;
      let pkg;
      try {
        pkg = parsePackage(new Uint8Array(buffer), kind);
      } catch (err) {
        entry.status = 'invalid-package';
        entry.error = String(err && err.message ? err.message : err);
        entry.finishedAt = Date.now();
        this.onLedgerChange(this.snapshotLedger());
        throw err;
      }
      if (bytes !== this.expectedBytes[kind]) {
        entry.status = 'size-mismatch';
        entry.error = `体积 ${bytes} != 约定 ${this.expectedBytes[kind]}`;
        entry.finishedAt = Date.now();
        this.onLedgerChange(this.snapshotLedger());
        throw new Error(entry.error);
      }
      entry.bytes = bytes;
      entry.status = 'ok';
      entry.finishedAt = Date.now();
      this.cache.set(kind, pkg);
      this.onLedgerChange(this.snapshotLedger());
      return pkg;
    })();

    this.inflight.set(kind, request);
    request.finally(() => {
      this.inflight.delete(kind);
    });
    return request;
  }

  reset() {
    this.cache.clear();
    this.inflight.clear();
    this.ledger.length = 0;
    this.seq = 0;
    this.onLedgerChange(this.snapshotLedger());
  }

  snapshotLedger() {
    const entries = this.ledger.map((e) => ({ ...e }));
    const totals = {
      A: { requests: 0, bytes: 0, ok: 0 },
      B: { requests: 0, bytes: 0, ok: 0 },
      totalBytes: 0,
      totalRequests: entries.length,
    };
    for (const e of entries) {
      if (totals[e.kind]) {
        totals[e.kind].requests += 1;
        totals[e.kind].bytes += e.bytes;
        if (e.status === 'ok') totals[e.kind].ok += 1;
      }
      totals.totalBytes += e.bytes;
    }
    return { entries, totals };
  }
}
