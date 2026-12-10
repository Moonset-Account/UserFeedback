// 传输层模型：同一地址按阅读语言返回校样；每次都要重验；
// 按语言分槽的校验缓存；一个起始空缓存的窗口最多传三份正文。

import {
  BODY_BYTES,
  buildBody,
  etagFor,
  matchesIfNoneMatch,
} from './proof.js';

export const WINDOW_BUDGET = 3;
export const CACHE_CONTROL = 'no-cache, must-revalidate';

export class BudgetExceededError extends Error {
  constructor(transmissions, budget) {
    super(
      `窗口正文预算超限：已传 ${transmissions.length} 份，预算 ${budget} 份`,
    );
    this.name = 'BudgetExceededError';
    this.transmissions = transmissions.map((t) => ({ ...t }));
  }
}

export class ProtocolError extends Error {
  constructor(message) {
    super(message);
    this.name = 'ProtocolError';
  }
}

// 服务端：每种语言各自持有版本号和完整正文。
export class ProofServer {
  constructor(initialVersions = { zh: 1, ja: 1 }) {
    this._versions = { ...initialVersions };
    this._responded = []; // 仅供观测，不参与判定
  }

  version(lang) {
    if (!Object.hasOwn(this._versions, lang)) {
      throw new ProtocolError(`未知语言: ${String(lang)}`);
    }
    return this._versions[lang];
  }

  // 模拟编辑发布新版本；返回新版本号。
  bump(lang) {
    this.version(lang);
    this._versions[lang] += 1;
    return this._versions[lang];
  }

  // 演示用：把所有语言版本重置到指定版本。
  reset(versions = { zh: 1, ja: 1 }) {
    for (const [lang, v] of Object.entries(versions)) {
      this.version(lang);
      if (!Number.isInteger(v) || v < 1) {
        throw new ProtocolError(`版本必须是正整数: ${String(v)}`);
      }
    }
    this._versions = { ...versions };
  }

  // 每次响应都带 no-cache, must-revalidate，读者必须重验。
  respond(lang, ifNoneMatch) {
    const version = this.version(lang);
    const etag = etagFor(lang, version);
    const headers = {
      'Cache-Control': CACHE_CONTROL,
      ETag: etag,
      'Content-Language': lang === 'zh' ? 'zh-CN' : 'ja-JP',
      Vary: 'Accept-Language',
    };
    this._responded.push({ lang, version, ifNoneMatch: ifNoneMatch ?? null });

    if (matchesIfNoneMatch(ifNoneMatch, etag)) {
      return {
        status: 304,
        lang,
        version,
        etag,
        headers,
        body: null,
        bodyBytes: 0,
        notModified: true,
      };
    }

    const body = buildBody(lang, version);
    return {
      status: 200,
      lang,
      version,
      etag,
      headers,
      body,
      bodyBytes: BODY_BYTES,
      notModified: false,
    };
  }

  get responded() {
    return this._responded.map((r) => ({ ...r }));
  }
}

// 读者窗口：持有按语言分槽的缓存（跨多次重开保留），
// 记录本窗口实际传真出去的正文份数与字节数。
export class ReaderWindow {
  constructor(server, { budget = WINDOW_BUDGET } = {}) {
    if (!(server instanceof ProofServer)) {
      throw new TypeError('ReaderWindow 需要一个 ProofServer');
    }
    this.server = server;
    this.budget = budget;
    this.slots = new Map(); // lang -> { etag, version, body }
    this.transmissions = []; // 真正下发正文的响应
    this.log = []; // 每次读取的观测记录
    this.bodyBytes = 0;
  }

  get empty() {
    return this.slots.size === 0;
  }

  get remainingBudget() {
    return Math.max(0, this.budget - this.transmissions.length);
  }

  // 一次阅读：带上该语言槽的 ETag 去重验。
  read(lang, { record = true } = {}) {
    const slot = this.slots.get(lang) ?? null;
    const ifNoneMatch = slot ? slot.etag : undefined;
    const res = this.server.respond(lang, ifNoneMatch);

    let entry;
    if (res.status === 304) {
      if (!slot) {
        throw new ProtocolError('收到 304，但本窗口没有该语言的缓存可复用');
      }
      entry = {
        status: 304,
        lang,
        version: slot.version,
        etag: slot.etag,
        notModified: true,
        body: slot.body,
        bodyBytes: 0,
        revalidated: true,
        budgetUsed: this.transmissions.length,
      };
    } else if (res.status === 200) {
      if (this.transmissions.length >= this.budget) {
        throw new BudgetExceededError(this.transmissions, this.budget);
      }
      entry = {
        status: 200,
        lang,
        version: res.version,
        etag: res.etag,
        notModified: false,
        body: res.body,
        bodyBytes: res.bodyBytes,
        revalidated: true,
        budgetUsed: this.transmissions.length + 1,
      };
      this.transmissions.push({
        lang,
        version: res.version,
        etag: res.etag,
        bytes: res.bodyBytes,
      });
      this.bodyBytes += res.bodyBytes;
      // 新正文覆盖该语言槽；其他语言的槽原样保留，交错重开不会失效。
      this.slots.set(lang, {
        etag: res.etag,
        version: res.version,
        body: res.body,
      });
    } else {
      throw new ProtocolError(`意外状态码: ${res.status}`);
    }

    if (record) this.log.push(entry);
    return entry;
  }
}

// 便捷构造：冷窗口（起始空缓存）。
export function coldWindow(server, options) {
  return new ReaderWindow(server, options);
}
