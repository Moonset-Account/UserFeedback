// 本地主机目录（合成数据用）：维护“公钥标识 -> 当前公钥/显示别名/私钥”。
//
// 关键语义：
//   - 显示别名 alias 是可变的展示标签，rename() 只改别名，公钥标识不变，
//     因此基于 keyId 的授权与已建立链路完全不受影响；
//   - rotate() 为同一主机生成新的 Ed25519 密钥对与新 keyId，并把旧 keyId
//     标记为 inactive（被取代）。旧链路上的绑定仍引用旧 keyId，模型在
//     签名前的密钥新鲜度检查中会以 KEY_NOT_ACTIVE 拒绝，调用方必须用新
//     公钥标识重新提交整条会话绑定链。

import { ERROR_CODES, SigningProxyError } from './errors.js';
import { generateHostKeyPair, keyIdFromPublicKey } from './crypto.js';

export class HostDirectory {
  #records = new Map(); // keyId -> internal record

  /**
   * 登记一台主机的当前公钥。
   * @param {object} [input]
   * @param {{keyId:string,publicKey:any,privateKey?:any}} [input.keyPair] 已生成的密钥对
   * @param {import('node:crypto').KeyObject} [input.publicKey] 直接给公钥
   * @param {import('node:crypto').KeyObject} [input.privateKey]
   * @param {string} [input.keyId] 与 publicKey 配套的标识（缺省自动派生）
   * @param {string} [input.alias] 显示别名
   * @returns {{keyId:string, alias:string, active:boolean, supersededBy:string|null}}
   */
  register(input = {}) {
    let keyPair;
    if (input.keyPair) {
      keyPair = input.keyPair;
    } else if (input.publicKey) {
      keyPair = {
        keyId: input.keyId ?? keyIdFromPublicKey(input.publicKey),
        publicKey: input.publicKey,
        privateKey: input.privateKey ?? null,
        label: input.alias ?? input.keyId ?? 'host',
      };
    } else {
      keyPair = generateHostKeyPair(input.alias ?? input.label ?? 'host');
    }

    if (this.#records.has(keyPair.keyId)) {
      throw new SigningProxyError(
        ERROR_CODES.VALIDATION,
        `公钥标识已登记: ${keyPair.keyId}`,
      );
    }

    const record = {
      keyId: keyPair.keyId,
      alias: input.alias ?? keyPair.label ?? keyPair.keyId,
      publicKey: keyPair.publicKey,
      privateKey: keyPair.privateKey ?? null,
      active: true,
      supersededBy: null,
      registeredAt: new Date().toISOString(),
    };
    this.#records.set(record.keyId, record);
    return this.describe(record.keyId);
  }

  /**
   * 仅修改显示别名；授权锚点 keyId 与公钥均不变。
   * @param {string} keyId
   * @param {string} alias
   */
  rename(keyId, alias) {
    const record = this.#require(keyId);
    if (typeof alias !== 'string' || alias.trim() === '') {
      throw new SigningProxyError(
        ERROR_CODES.VALIDATION,
        '别名必须是非空字符串',
      );
    }
    record.alias = alias;
    return this.describe(keyId);
  }

  /**
   * 轮换底层公钥：旧 keyId 失效并指向新 keyId。
   * @param {string} oldKeyId
   * @param {{alias?:string}} [options]
   * @returns {{previous: object, current: object}}
   */
  rotate(oldKeyId, options = {}) {
    const oldRecord = this.#require(oldKeyId);
    const next = generateHostKeyPair(options.alias ?? oldRecord.alias);

    oldRecord.active = false;
    oldRecord.supersededBy = next.keyId;

    const nextRecord = {
      keyId: next.keyId,
      alias: options.alias ?? oldRecord.alias,
      publicKey: next.publicKey,
      privateKey: next.privateKey,
      active: true,
      supersededBy: null,
      registeredAt: new Date().toISOString(),
    };
    this.#records.set(nextRecord.keyId, nextRecord);

    return { previous: this.describe(oldKeyId), current: this.describe(next.keyId) };
  }

  /** @param {string} keyId */
  isActiveKey(keyId) {
    const record = this.#records.get(keyId);
    return Boolean(record && record.active);
  }

  /** @param {string} keyId */
  has(keyId) {
    return this.#records.has(keyId);
  }

  /** 公开描述（不含私钥）；等价于 describe(keyId)。 @param {string} keyId */
  get(keyId) {
    return this.describe(keyId);
  }

  /** @param {string} keyId */
  aliasOf(keyId) {
    return this.#require(keyId).alias;
  }

  /** @param {string} keyId */
  getPublicKey(keyId) {
    return this.#require(keyId).publicKey;
  }

  /** @param {string} keyId */
  getPrivateKey(keyId) {
    return this.#require(keyId).privateKey;
  }

  /** @returns {Array<{keyId:string,alias:string,active:boolean,supersededBy:string|null}>} */
  list() {
    return [...this.#records.values()].map((record) => this.describe(record.keyId));
  }

  /**
   * 公开描述（不含私钥）。
   * @param {string} keyId
   */
  describe(keyId) {
    const record = this.#require(keyId);
    return {
      keyId: record.keyId,
      alias: record.alias,
      active: record.active,
      supersededBy: record.supersededBy,
      registeredAt: record.registeredAt,
    };
  }

  #require(keyId) {
    const record = this.#records.get(keyId);
    if (!record) {
      throw new SigningProxyError(
        ERROR_CODES.UNKNOWN_SESSION,
        `主机目录中没有公钥标识 ${keyId}`,
      );
    }
    return record;
  }
}
