/**
 * 密封批注题面 —— 同构核心逻辑（浏览器 / Node 均可运行，不依赖 DOM）。
 *
 * 约定（与随题合成样例一致）：
 *  - 两代正文分别使用独立的 16 字节 AES-128-GCM 密钥（version 1 = 旧钥，version 2 = 新钥）。
 *  - 每条合法消息使用唯一的 12 字节 IV；GCM 认证标签固定 16 字节，信封中 tag 与 ciphertext 分开携带。
 *  - 第 7、14、21…… 条样例记录的标签末位被翻转，解密必然得到认证失败 -> “不可读”标记。
 *  - 整次访问内，每个实际出现的密钥版本只允许从原始密钥字节 importKey 一次；
 *    标签损坏等拒绝项发生在导入成功之后，绝不能触发重复导入。
 */

export const ALGORITHM = 'AES-GCM';
export const KEY_BYTES = 16; // AES-128
export const IV_BYTES = 12; // GCM 推荐 96 bit IV
export const TAG_BYTES = 16; // 128 bit 认证标签
export const TAG_LENGTH_BITS = TAG_BYTES * 8;

/** 损坏记录在两个页面上统一显示的标记文案（题面要求的“不可读标记”）。 */
export const UNREADABLE_TEXT = '不可读';

export const STATUS = Object.freeze({
  OK: 'ok',
  UNREADABLE: 'unreadable', // GCM 认证失败（标签/密文/IV 被改动）
  MALFORMED: 'malformed', // 信封编码或字段长度非法
  MISSING_KEY: 'missing-key', // 信封版本在本次访问中没有配置原始密钥
  ERROR: 'error', // 其他未预期错误
});

export class EnvelopeError extends Error {
  constructor(code, message) {
    super(message || code);
    this.name = 'EnvelopeError';
    this.code = code;
  }
}

/* ------------------------------------------------------------------ */
/* 字节 / Base64 / Hex 编解码（浏览器与 Node 18+ 均有 atob/btoa）        */
/* ------------------------------------------------------------------ */

export function bytesToBase64(bytes) {
  if (!(bytes instanceof Uint8Array)) {
    throw new TypeError('bytesToBase64 需要 Uint8Array');
  }
  let binary = '';
  const CHUNK = 0x8000; // 分块，避免 String.fromCharCode(...大数组) 栈溢出
  for (let i = 0; i < bytes.length; i += CHUNK) {
    binary += String.fromCharCode(...bytes.subarray(i, Math.min(i + CHUNK, bytes.length)));
  }
  return btoa(binary);
}

export function base64ToBytes(input) {
  if (typeof input !== 'string') {
    throw new EnvelopeError('bad-base64', 'Base64 输入不是字符串');
  }
  // 同时接受标准 Base64 与 Base64URL。
  let normalized = input.trim().replace(/-/g, '+').replace(/_/g, '/');
  normalized = normalized.replace(/\s+/g, '');
  while (normalized.length % 4 !== 0) normalized += '=';
  let binary;
  try {
    binary = atob(normalized);
  } catch {
    throw new EnvelopeError('bad-base64', 'Base64 解码失败');
  }
  const out = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) out[i] = binary.charCodeAt(i);
  return out;
}

export function hexToBytes(hex) {
  if (typeof hex !== 'string' || !/^[0-9a-fA-F]+$/.test(hex) || hex.length % 2 !== 0) {
    throw new EnvelopeError('bad-hex', '非法的十六进制密钥字节');
  }
  const out = new Uint8Array(hex.length / 2);
  for (let i = 0; i < out.length; i += 1) {
    out[i] = Number.parseInt(hex.slice(i * 2, i * 2 + 2), 16);
  }
  return out;
}

export function bytesToHex(bytes) {
  return [...bytes].map((b) => b.toString(16).padStart(2, '0')).join('');
}

export function concatBytes(...parts) {
  const total = parts.reduce((n, p) => n + p.length, 0);
  const out = new Uint8Array(total);
  let offset = 0;
  for (const part of parts) {
    out.set(part, offset);
    offset += part.length;
  }
  return out;
}

/* ------------------------------------------------------------------ */
/* 信封解析：{ ver, iv, tag, ciphertext }                               */
/* ------------------------------------------------------------------ */

/** 版本号归一化为稳定字符串键（"1" / "2"），拒绝 0、负数、小数、空串。 */
export function normalizeVersion(version) {
  if (typeof version === 'number' && Number.isInteger(version) && version > 0) {
    return String(version);
  }
  if (typeof version === 'string' && /^[1-9]\d*$/.test(version.trim())) {
    return String(Number(version.trim()));
  }
  throw new EnvelopeError('bad-version', `非法的密钥版本: ${String(version)}`);
}

/**
 * 校验并解析密封信封。任何结构/长度问题都抛 EnvelopeError，
 * 由 decryptRecord 归为 malformed，而不是让整页中断。
 */
export function parseEnvelope(envelope) {
  if (!envelope || typeof envelope !== 'object' || Array.isArray(envelope)) {
    throw new EnvelopeError('missing-envelope', '缺少密封信封对象');
  }
  const ver = normalizeVersion(envelope.ver);

  let iv;
  let tag;
  let ciphertext;
  try {
    iv = base64ToBytes(envelope.iv);
  } catch (err) {
    if (err instanceof EnvelopeError) throw new EnvelopeError('bad-iv', `IV ${err.message}`);
    throw err;
  }
  try {
    tag = base64ToBytes(envelope.tag);
  } catch (err) {
    if (err instanceof EnvelopeError) throw new EnvelopeError('bad-tag', `认证标签 ${err.message}`);
    throw err;
  }
  try {
    ciphertext = base64ToBytes(envelope.ciphertext);
  } catch (err) {
    if (err instanceof EnvelopeError) throw new EnvelopeError('bad-ciphertext', `密文 ${err.message}`);
    throw err;
  }

  if (iv.length !== IV_BYTES) {
    throw new EnvelopeError('bad-iv-length', `IV 必须为 ${IV_BYTES} 字节，实际 ${iv.length} 字节`);
  }
  if (tag.length !== TAG_BYTES) {
    throw new EnvelopeError('bad-tag-length', `认证标签必须为 ${TAG_BYTES} 字节，实际 ${tag.length} 字节`);
  }
  if (ciphertext.length === 0) {
    throw new EnvelopeError('empty-ciphertext', '密文为空');
  }

  return { ver, iv, tag, ciphertext };
}

function isAuthenticationFailure(err) {
  if (!err) return false;
  // WebCrypto（浏览器与 Node WebCrypto）在 GCM 标签校验失败时拒绝为 OperationError。
  if (err.name === 'OperationError') return true;
  const msg = String(err.message || '');
  return /authentication|auth tag|tag.*(mismatch|invalid)|unsupported state|decrypt failed/i.test(msg);
}

/* ------------------------------------------------------------------ */
/* KeyStore：每个版本的原始密钥字节在一次访问内只导入一次                 */
/* ------------------------------------------------------------------ */

export class KeyStore {
  /**
   * @param {object} [options]
   * @param {SubtleCrypto} [options.subtle] 可注入（测试用间谍/Node webcrypto）；
   *        默认使用全局 crypto.subtle（浏览器安全上下文）。
   */
  constructor(options = {}) {
    this.subtle = options.subtle ?? (globalThis.crypto && globalThis.crypto.subtle);
    if (!this.subtle || typeof this.subtle.importKey !== 'function') {
      throw new Error('当前环境没有可用的 SubtleCrypto（请通过 HTTPS/localhost 或 Node 18+ 运行）');
    }

    /** @type {Map<string, Uint8Array>} 版本 -> 原始密钥字节（配置但尚未导入也在此） */
    this._raw = new Map();
    /** @type {Map<string, CryptoKey>} 版本 -> 已导入的 CryptoKey */
    this._keys = new Map();
    /** @type {Map<string, Promise<CryptoKey>>} 并发去重：同一版本的导入只发一次 */
    this._pending = new Map();

    /** 实际调用 subtle.importKey('raw', ...) 的次数（题面核验指标）。 */
    this.importCount = 0;
    /** 每次原始字节导入的审计记录（仅合成样例，不含任何外部凭据）。 */
    this.importLog = [];
    /** 实际执行 GCM 解密的次数。 */
    this.decryptCount = 0;
  }

  /** 登记某版本的 16 字节原始密钥；不立即导入，首次解密该版本时才惰性导入。 */
  configure(version, rawKeyBytes) {
    const v = normalizeVersion(version);
    if (!(rawKeyBytes instanceof Uint8Array)) {
      throw new EnvelopeError('bad-key-bytes', '密钥必须是 Uint8Array 原始字节');
    }
    if (rawKeyBytes.length !== KEY_BYTES) {
      throw new EnvelopeError(
        'bad-key-length',
        `版本 v${v} 的密钥必须为 ${KEY_BYTES} 字节（AES-128），实际 ${rawKeyBytes.length} 字节`,
      );
    }
    this._raw.set(v, rawKeyBytes);
    return this;
  }

  isConfigured(version) {
    try {
      return this._raw.has(normalizeVersion(version));
    } catch {
      return false;
    }
  }

  /**
   * 取得某版本的 CryptoKey。
   * 关键保证：无论多少条记录（含标签损坏记录）请求同一版本，
   * importKey 对该版本最多实际调用一次；并发请求共享同一个导入 Promise。
   */
  async getKey(version) {
    const v = normalizeVersion(version);

    const cached = this._keys.get(v);
    if (cached) return cached;

    const pending = this._pending.get(v);
    if (pending) return pending;

    const raw = this._raw.get(v);
    if (!raw) {
      const error = new Error(`本次访问未配置密钥版本 v${v} 的原始密钥字节`);
      error.code = 'NO_KEY';
      error.version = v;
      throw error;
    }

    // 计数点紧贴真实 importKey 调用；缓存/Promise 去重保证每版本只到这里一次。
    this.importCount += 1;
    this.importLog.push({ version: v, keyBytes: raw.length, importSeq: this.importCount });

    const importPromise = this.subtle
      .importKey('raw', raw, { name: ALGORITHM }, false, ['decrypt'])
      .then((cryptoKey) => {
        this._keys.set(v, cryptoKey);
        this._pending.delete(v);
        return cryptoKey;
      })
      .catch((err) => {
        // 仅在导入本身失败时清除在途状态，允许上层显式重建会话；
        // 标签损坏发生在 decrypt 阶段，永远不会走到这里。
        this._pending.delete(v);
        throw err;
      });

    this._pending.set(v, importPromise);
    return importPromise;
  }

  /** 解析信封并用对应版本密钥做 AES-GCM 解密；返回明文 Uint8Array。 */
  async decrypt(envelope) {
    const parsed = parseEnvelope(envelope);
    const key = await this.getKey(parsed.ver);
    this.decryptCount += 1;
    // WebCrypto 的 AES-GCM 要求“密文 || 标签”拼接输入。
    const sealed = concatBytes(parsed.ciphertext, parsed.tag);
    const plain = await this.subtle.decrypt(
      { name: ALGORITHM, iv: parsed.iv, tagLength: TAG_LENGTH_BITS },
      key,
      sealed,
    );
    return { parsed, plainBytes: new Uint8Array(plain) };
  }

  /** 供页面/测试展示的不可变快照。 */
  snapshot() {
    return {
      importCount: this.importCount,
      decryptCount: this.decryptCount,
      configuredVersions: [...this._raw.keys()].sort(),
      importedVersions: [...this._keys.keys()].sort((a, b) => Number(a) - Number(b)),
      importLog: this.importLog.map((entry) => ({ ...entry })),
    };
  }
}

/* ------------------------------------------------------------------ */
/* 单条记录解密 -> 统一结果模型（绝不抛异常到批处理层）                    */
/* ------------------------------------------------------------------ */

/**
 * @returns {Promise<
 *  | { ok:true, status:'ok', version:string, plaintext:object }
 *  | { ok:false, status:'unreadable'|'malformed'|'missing-key'|'error', code:string }
 * >}
 */
export async function decryptRecord(store, envelope) {
  let outcome;
  try {
    outcome = await store.decrypt(envelope);
  } catch (err) {
    if (err instanceof EnvelopeError) {
      return { ok: false, status: STATUS.MALFORMED, code: err.code };
    }
    if (err && err.code === 'NO_KEY') {
      return { ok: false, status: STATUS.MISSING_KEY, code: 'no-key', version: err.version || null };
    }
    if (isAuthenticationFailure(err)) {
      // 标签末位翻转 / 密文改动 / IV 改动都会在此被 GCM 拒绝。
      return { ok: false, status: STATUS.UNREADABLE, code: 'tag-authentication-failed' };
    }
    return {
      ok: false,
      status: STATUS.ERROR,
      code: (err && err.name) || 'decrypt-failed',
      message: String((err && err.message) || err),
    };
  }

  let plaintext;
  try {
    plaintext = JSON.parse(new TextDecoder().decode(outcome.plainBytes));
  } catch {
    return { ok: false, status: STATUS.MALFORMED, code: 'bad-plaintext-json' };
  }
  if (!plaintext || typeof plaintext !== 'object' || Array.isArray(plaintext)) {
    return { ok: false, status: STATUS.MALFORMED, code: 'bad-plaintext-shape' };
  }
  return { ok: true, status: STATUS.OK, version: outcome.parsed.ver, plaintext };
}

/** 批量处理：Promise.all 保序，结果下标与 records 一一对应。 */
export async function processRecords(store, records) {
  return Promise.all(records.map((record) => decryptRecord(store, record.envelope)));
}

/* ------------------------------------------------------------------ */
/* 页面投影（防御性数据最小化的唯一出口）                                */
/* ------------------------------------------------------------------ */

/** 内部审稿页模型：保留作者编号 + 摘要。declaredVersion 取自信封外层声明版本（失败行也可展示）。 */
export function reviewRow(seq, result, declaredVersion = null) {
  if (result.ok) {
    return {
      page: 'review',
      seq,
      status: STATUS.OK,
      version: result.version,
      authorNo: result.plaintext.authorNo ?? null,
      summary: typeof result.plaintext.summary === 'string' ? result.plaintext.summary : '',
    };
  }
  return {
    page: 'review',
    seq,
    status: result.status,
    code: result.code,
    version: result.version || declaredVersion || null,
    marker: UNREADABLE_TEXT,
  };
}

/**
 * 公开页模型：白名单投影，只保留“编号”。
 * 明确不复制 summary / 正文 / 版本等任何额外字段，渲染层也只读取 authorNo；
 * 版本与导入台账属于页面级运维统计，由统计区单独展示，不进入行模型。
 */
export function publicRow(seq, result) {
  if (result.ok) {
    return {
      page: 'public',
      seq,
      status: STATUS.OK,
      authorNo: result.plaintext.authorNo ?? null,
    };
  }
  return { page: 'public', seq, status: result.status, code: result.code, marker: UNREADABLE_TEXT };
}

export function summarizeRows(rows) {
  const stats = { total: rows.length, ok: 0, unreadable: 0, malformed: 0, missingKey: 0, error: 0 };
  for (const row of rows) {
    if (row.status === STATUS.OK) stats.ok += 1;
    else if (row.status === STATUS.UNREADABLE) stats.unreadable += 1;
    else if (row.status === STATUS.MALFORMED) stats.malformed += 1;
    else if (row.status === STATUS.MISSING_KEY) stats.missingKey += 1;
    else stats.error += 1;
  }
  stats.rejected = stats.total - stats.ok;
  return stats;
}
