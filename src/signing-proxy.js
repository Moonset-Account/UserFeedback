// 目的地受限的签名代理模型（核心）。
//
// 模型把一次“经两级代理请求签名”建模为一条按父会话依次链接的会话绑定链：
//   - submitBinding() 提交一个绑定节点（必须先提交其父会话，否则抛 UNKNOWN_PARENT）；
//   - 每个绑定的外部验证由测试提供的 verifyBinding 回调完成，回包可以乱序到达；
//   - 绑定状态机：pending -> confirmed；失败/断开 -> rejected / broken，
//     且任一节点失败都会把其子树全部标记为失去资格；
//   - sign() 面向链尾（末跳）会话发起签名：必须等待链上“所有必要绑定”均确认，
//     再做策略/用途/密钥新鲜度/目的地校验，最后调用签名器产出带链路摘要的签名制品。

import { randomBytes } from 'node:crypto';

import { ERROR_CODES, SigningProxyError } from './errors.js';
import { evaluateHop, normalizePolicy } from './policy.js';
import {
  canonicalJson,
  sha256Hex,
  signMessage,
} from './crypto.js';

function deferred() {
  /** @type {{promise: Promise<unknown>, resolve: (value?: unknown) => void, reject: (error?: unknown) => void}} */
  const box = {};
  box.promise = new Promise((resolve, reject) => {
    box.resolve = resolve;
    box.reject = reject;
  });
  return box;
}

function toIso(value) {
  if (value === undefined || value === null) return null;
  return value instanceof Date ? value.toISOString() : String(value);
}

function requireNonEmptyString(value, fieldLabel) {
  if (typeof value !== 'string' || value.trim() === '') {
    throw new SigningProxyError(
      ERROR_CODES.VALIDATION,
      `绑定字段 ${fieldLabel} 必须是非空字符串`,
    );
  }
  return value;
}

/**
 * 校验会话绑定的题面四要素（父会话、当前主机公钥标识、远端用户、一次性会话编号）。
 * 结构错误同步抛出 SigningProxyError(VALIDATION_ERROR)。
 * @param {unknown} input
 * @returns {{sessionId:string, parentSessionId:string|null, hostKeyId:string, remoteUser:string, alias:string|null}}
 */
function validateBindingInput(input) {
  if (!input || typeof input !== 'object' || Array.isArray(input)) {
    throw new SigningProxyError(
      ERROR_CODES.VALIDATION,
      '会话绑定必须是包含 sessionId/parentSessionId/hostKeyId/remoteUser 的对象',
    );
  }
  const binding = /** @type {Record<string, unknown>} */ (input);

  const sessionId = requireNonEmptyString(
    binding.sessionId,
    'sessionId（一次性会话编号）',
  );
  const hostKeyId = requireNonEmptyString(
    binding.hostKeyId,
    'hostKeyId（当前主机公钥标识）',
  );
  const remoteUser = requireNonEmptyString(
    binding.remoteUser,
    'remoteUser（远端用户）',
  );

  let parentSessionId = null;
  if (binding.parentSessionId !== undefined && binding.parentSessionId !== null) {
    parentSessionId = requireNonEmptyString(
      binding.parentSessionId,
      'parentSessionId（父会话）',
    );
  }

  let alias = null;
  if (binding.alias !== undefined && binding.alias !== null) {
    if (typeof binding.alias !== 'string') {
      throw new SigningProxyError(
        ERROR_CODES.VALIDATION,
        'alias（主机显示别名）必须是字符串',
      );
    }
    alias = binding.alias;
  }

  return { sessionId, parentSessionId, hostKeyId, remoteUser, alias };
}

/**
 * 默认签名器：使用 HostDirectory 中链尾主机（末跳签名端点）的 Ed25519 私钥。
 * @param {import('./host-directory.js').HostDirectory | null} directory
 */
function createDefaultSigner(directory) {
  return async function defaultEd25519Signer({ message, attestation }) {
    if (!directory || typeof directory.getPrivateKey !== 'function') {
      throw new SigningProxyError(
        ERROR_CODES.SIGNING_FAILED,
        '未提供签名密钥：请传入包含末跳主机私钥的 HostDirectory，或自定义 signer 回调',
      );
    }
    const privateKey = directory.getPrivateKey(attestation.signerKeyId);
    if (!privateKey) {
      throw new SigningProxyError(
        ERROR_CODES.SIGNING_FAILED,
        `目录中没有签名主机 ${attestation.signerKeyId} 的私钥`,
      );
    }
    return signMessage(message, privateKey);
  };
}

/**
 * @typedef {Object} BindingInput
 * @property {string} sessionId       一次性会话编号（本绑定节点的唯一编号）
 * @property {string | null} parentSessionId 父会话编号；根节点为 null
 * @property {string} hostKeyId       当前主机公钥标识（授权身份锚点）
 * @property {string} remoteUser      远端用户/账号
 * @property {string} [alias]         主机显示别名（仅展示，不参与授权）
 */

/**
 * @typedef {Object} BindingHandle
 * @property {string} sessionId
 * @property {string} status 当前状态快照（pending|confirmed|rejected|broken）
 * @property {Promise<object>} ready 确认后 resolve 快照；失败/断开后 reject SigningProxyError
 * @property {() => object} snapshot 返回当前公开快照
 * @property {(reason?: string) => {sessionId:string, reason:string, affected:string[]}} disconnect
 */

export class SigningProxyModel {
  /**
   * @param {Object} options
   * @param {object} options.policy 密钥所有者策略（见 policy.js 文档）
   * @param {(binding: object, context: {model: SigningProxyModel}) => boolean | {ok:boolean, reason?:string} | Promise<boolean | {ok:boolean, reason?:string}>} options.verifyBinding
   *        测试提供的绑定验证回调；可返回可控时序的 Promise 以模拟乱序回包。
   * @param {import('./host-directory.js').HostDirectory} [options.directory]
   *        可选主机目录，用于别名展示与公钥轮换新鲜度检查；默认签名器也依赖它。
   * @param {(ctx: {message:string, attestation:object, chain:object[], leaf:object, directory:any}) => string | Promise<string>} [options.signer]
   *        自定义签名器；缺省用目录中链尾主机 Ed25519 私钥签名。
   * @param {() => Date | string} [options.clock] 可注入时钟（测试用）。
   */
  constructor(options = {}) {
    if (!options || typeof options !== 'object') {
      throw new SigningProxyError(
        ERROR_CODES.VALIDATION,
        '构造参数必须是对象',
      );
    }
    this._policy = normalizePolicy(options.policy);

    if (typeof options.verifyBinding !== 'function') {
      throw new SigningProxyError(
        ERROR_CODES.VALIDATION,
        '必须提供 verifyBinding 验证回调（由测试/验证方实现）',
      );
    }
    this._verifyBinding = options.verifyBinding;
    this._directory = options.directory ?? null;
    this._signer = options.signer ?? createDefaultSigner(this._directory);
    if (typeof this._signer !== 'function') {
      throw new SigningProxyError(
        ERROR_CODES.VALIDATION,
        'options.signer 必须是函数',
      );
    }
    this._clock =
      typeof options.clock === 'function' ? options.clock : () => new Date();

    /** @type {Map<string, any>} sessionId -> 内部记录 */
    this._records = new Map();
    /** @type {Map<string, Set<string>>} parentSessionId -> 直接子节点 sessionId */
    this._children = new Map();
  }

  /** 当前已规范化策略的只读副本。 */
  get policy() {
    return structuredCloneSafe(this._policy);
  }

  /**
   * 密钥所有者更新策略（例如公钥轮换后下发包含新 keyId 的授权）。
   * @param {object} policy
   */
  setPolicy(policy) {
    this._policy = normalizePolicy(policy);
  }

  /**
   * 提交一个依次建立的会话绑定。
   * 结构错误（缺字段/重复编号/父会话不存在）同步抛出；
   * 策略拒绝、验证失败或断链以异步状态体现（见返回 handle 的 ready/status）。
   * @param {BindingInput} input
   * @returns {BindingHandle}
   */
  submitBinding(input) {
    const data = validateBindingInput(input);

    if (this._records.has(data.sessionId)) {
      throw new SigningProxyError(
        ERROR_CODES.DUPLICATE_SESSION,
        `一次性会话编号重复: ${data.sessionId}`,
        { sessionId: data.sessionId },
      );
    }

    /** @type {any} */
    let parentRecord = null;
    let depth = 0;
    if (data.parentSessionId !== null) {
      parentRecord = this._records.get(data.parentSessionId) ?? null;
      if (!parentRecord) {
        throw new SigningProxyError(
          ERROR_CODES.UNKNOWN_PARENT,
          `父会话 ${data.parentSessionId} 尚未建立：绑定必须按依次建立的顺序提交`,
          { sessionId: data.sessionId, parentSessionId: data.parentSessionId },
        );
      }
      depth = parentRecord.depth + 1;
    }

    const record = {
      sessionId: data.sessionId,
      parentSessionId: data.parentSessionId,
      hostKeyId: data.hostKeyId,
      remoteUser: data.remoteUser,
      alias: data.alias,
      depth,
      status: 'pending', // pending | confirmed | rejected | broken
      error: null,
      reason: null,
      createdAt: this._clock(),
      confirmedAt: null,
      settledAt: null,
      disconnectedAt: null,
      deferred: deferred(),
    };
    this._records.set(record.sessionId, record);

    if (record.parentSessionId !== null) {
      if (!this._children.has(record.parentSessionId)) {
        this._children.set(record.parentSessionId, new Set());
      }
      this._children.get(record.parentSessionId).add(record.sessionId);
    }

    // 1) 祖先链已失败/断开 -> 新节点天然没有签名资格。
    const brokenAncestor = this.#findBrokenAncestor(record);
    if (brokenAncestor) {
      this._failRecord(
        record,
        ERROR_CODES.CHAIN_BROKEN,
        `祖先绑定 ${brokenAncestor.sessionId} 已处于 ${brokenAncestor.status} 状态，后代 ${record.sessionId} 不再具有签名资格`,
        { causedBy: brokenAncestor.sessionId },
      );
      return this.#createHandle(record);
    }

    // 2) 逐跳策略校验（数据层面，提交时即可判定）。
    if (depth >= 1) {
      const hop = this._policy.hops[depth - 1];
      if (!hop) {
        this._failRecord(
          record,
          ERROR_CODES.POLICY_DENIED,
          `链路深度 ${depth} 超出策略跳数 ${this._policy.hops.length}：没有对应的第 ${depth} 跳规则`,
          { depth, policyHops: this._policy.hops.length },
        );
        return this.#createHandle(record);
      }
      const denial = evaluateHop(hop, parentRecord, record);
      if (denial) {
        this._failRecord(record, denial.code, denial.message, denial.details);
        return this.#createHandle(record);
      }
    }

    // 3) 公钥新鲜度（若接入了主机目录）：未登记或已被轮换取代的 keyId 直接拒绝。
    if (
      this._directory &&
      typeof this._directory.isActiveKey === 'function' &&
      !this._directory.isActiveKey(record.hostKeyId)
    ) {
      this._failRecord(
        record,
        ERROR_CODES.KEY_NOT_ACTIVE,
        `当前主机公钥标识 ${record.hostKeyId} 未登记或已随公钥轮换失效；底层公钥变更后必须重新建链`,
        { sessionId: record.sessionId, hostKeyId: record.hostKeyId },
      );
      return this.#createHandle(record);
    }

    // 4) 交给测试提供的验证回调（回包时序由测试控制）。
    this._startVerification(record);
    return this.#createHandle(record);
  }

  /**
   * 显式断开某个中转绑定（模拟代理链路中断/撤销）。
   * 该节点及其整棵后代子树都会被标记为 broken，失去签名资格。
   * @param {string} sessionId
   * @param {{reason?: string} | string} [options]
   * @returns {{sessionId:string, reason:string, affected:string[]}}
   */
  disconnect(sessionId, options = {}) {
    const root = this._records.get(sessionId);
    if (!root) {
      throw new SigningProxyError(
        ERROR_CODES.UNKNOWN_SESSION,
        `未知会话绑定: ${sessionId}`,
        { sessionId },
      );
    }
    const reason =
      typeof options === 'string'
        ? options
        : options?.reason ?? '中转绑定被显式断开';

    /** @type {string[]} */
    const affected = [];
    const walk = (record, causedBy) => {
      affected.push(record.sessionId);
      this._breakBinding(record, reason, causedBy);
      for (const childId of this._children.get(record.sessionId) ?? []) {
        const child = this._records.get(childId);
        if (child) walk(child, record.sessionId);
      }
    };
    walk(root, null);
    return { sessionId, reason, affected };
  }

  /** 查询单个绑定的公开状态；不存在返回 null。 */
  getBinding(sessionId) {
    const record = this._records.get(sessionId);
    return record ? this.#publicRecord(record) : null;
  }

  /**
   * 返回从根到链尾（叶子）的绑定公开快照数组。
   * @param {string} leafSessionId
   * @returns {Array<object>}
   */
  getChain(leafSessionId) {
    return this._chainOf(this._requireRecord(leafSessionId)).map((r) =>
      this.#publicRecord(r),
    );
  }

  /**
   * 附带主机目录当前别名与密钥活跃状态的链路视图，
   * 用于观察“别名改变不影响授权”。
   */
  describeChain(leafSessionId) {
    return this._chainOf(this._requireRecord(leafSessionId)).map((record) => {
      const view = this.#publicRecord(record);
      let currentAlias = null;
      if (this._directory && typeof this._directory.aliasOf === 'function') {
        try {
          currentAlias = this._directory.aliasOf(record.hostKeyId);
        } catch {
          currentAlias = null;
        }
      }
      return {
        ...view,
        currentAlias,
        keyActive:
          this._directory && typeof this._directory.isActiveKey === 'function'
            ? this._directory.isActiveKey(record.hostKeyId)
            : null,
      };
    });
  }

  /**
   * 等待某条链上所有绑定完成验证（任一失败/断开则 reject 对应错误）。
   * @param {string} leafSessionId
   * @returns {Promise<Array<object>>}
   */
  async waitForChain(leafSessionId) {
    const chain = this._chainOf(this._requireRecord(leafSessionId));
    await Promise.all(chain.map((record) => record.deferred.promise));
    return chain.map((record) => this.#publicRecord(record));
  }

  /**
   * 发起目的地受限签名。
   *
   * @param {Object} request
   * @param {string} request.sessionId 链尾（末跳）一次性会话编号
   * @param {string} request.purpose 请求用途（必须在末跳 purposes 清单内）
   * @param {unknown} [request.payload] 待签负载（任意可 JSON 规范化的合成数据）
   * @param {string} [request.destinationKeyId] 可选：显式要求的目的地公钥标识
   * @param {string} [request.nonce] 可选：注入一次性随机数（测试用）
   * @returns {Promise<object>} 签名制品（含 signature，可用 verifyAttestation 校验）
   */
  async sign(request = {}) {
    const { sessionId, purpose } = request;
    const payload = request.payload === undefined ? null : request.payload;

    if (typeof sessionId !== 'string' || sessionId.trim() === '') {
      throw new SigningProxyError(
        ERROR_CODES.VALIDATION,
        'sign 需要 request.sessionId（链尾绑定的一次性会话编号）',
      );
    }
    if (typeof purpose !== 'string' || purpose.trim() === '') {
      throw new SigningProxyError(
        ERROR_CODES.VALIDATION,
        'sign 需要 request.purpose（请求用途）',
      );
    }

    const leaf = this._requireRecord(sessionId);
    const chain = this._chainOf(leaf); // 根 -> 链尾

    // 关键交错语义：早到的末跳签名请求必须等待链上“所有必要绑定”的验证结论。
    // Promise.all 在任一绑定失败/断开时立即抛出；全部确认后才继续。
    try {
      await Promise.all(chain.map((record) => record.deferred.promise));
    } catch (error) {
      if (error instanceof SigningProxyError) throw error;
      throw new SigningProxyError(
        ERROR_CODES.CHAIN_BROKEN,
        `链路 ${sessionId} 在等待绑定确认时失败: ${error?.message ?? error}`,
      );
    }

    // 兜底：处理“全部确认后、检查前被断开”的竞态（状态可能已从 confirmed 变 broken）。
    for (const record of chain) {
      if (record.status !== 'confirmed') {
        throw (
          record.error ??
          new SigningProxyError(
            ERROR_CODES.CHAIN_BROKEN,
            `绑定 ${record.sessionId} 当前状态为 ${record.status}，无签名资格`,
            { sessionId: record.sessionId, status: record.status },
          )
        );
      }
    }

    // 链路节点数必须与策略跳数吻合：根绑定 + 每跳一个终点绑定。
    const expectedNodes = this._policy.hops.length + 1;
    if (chain.length !== expectedNodes) {
      throw new SigningProxyError(
        ERROR_CODES.POLICY_DENIED,
        `链路包含 ${chain.length} 个绑定，但策略定义了 ${this._policy.hops.length} 跳（需要 ${expectedNodes} 个绑定）`,
        { chainLength: chain.length, expectedNodes, policyHops: this._policy.hops.length },
      );
    }

    // 签名时对每一跳重新做权威校验（策略可能已通过 setPolicy 更新）。
    for (let i = 1; i < chain.length; i += 1) {
      const hop = this._policy.hops[i - 1];
      const denial = evaluateHop(hop, chain[i - 1], chain[i]);
      if (denial) {
        throw new SigningProxyError(denial.code, denial.message, denial.details);
      }
    }

    // 末跳用途白名单。
    const lastHop = this._policy.hops[this._policy.hops.length - 1];
    if (!lastHop.purposes.includes(purpose)) {
      throw new SigningProxyError(
        ERROR_CODES.PURPOSE_NOT_ALLOWED,
        `用途 ${JSON.stringify(purpose)} 不在末跳 ${lastHop.id} 的可签清单 [${lastHop.purposes.join(', ')}] 内`,
        {
          purpose,
          allowedPurposes: [...lastHop.purposes],
          hopId: lastHop.id,
        },
      );
    }

    // 公钥新鲜度：别名变更不影响；底层公钥轮换后旧 keyId 必须重建链。
    if (this._directory && typeof this._directory.isActiveKey === 'function') {
      for (const record of chain) {
        if (!this._directory.isActiveKey(record.hostKeyId)) {
          throw new SigningProxyError(
            ERROR_CODES.KEY_NOT_ACTIVE,
            `绑定 ${record.sessionId} 的主机公钥标识 ${record.hostKeyId} 已失效（公钥轮换或未登记）；请用新公钥重新建立整条会话链`,
            { sessionId: record.sessionId, hostKeyId: record.hostKeyId },
          );
        }
      }
    }

    // 目的地受限：调用方可显式声明目标，必须与链尾主机公钥标识一致。
    if (request.destinationKeyId !== undefined) {
      if (
        typeof request.destinationKeyId !== 'string' ||
        request.destinationKeyId !== leaf.hostKeyId
      ) {
        throw new SigningProxyError(
          ERROR_CODES.DESTINATION_MISMATCH,
          `请求目的地 ${String(request.destinationKeyId)} 与链尾主机公钥标识 ${leaf.hostKeyId} 不一致`,
          {
            destinationKeyId: request.destinationKeyId,
            terminalKeyId: leaf.hostKeyId,
          },
        );
      }
    }

    const issuedAt = toIso(this._clock());
    const nonce =
      typeof request.nonce === 'string' && request.nonce ? request.nonce : randomBytes(16).toString('hex');

    const payloadHash = sha256Hex(canonicalJson(payload));
    const chainView = chain.map((record) => ({
      sessionId: record.sessionId,
      parentSessionId: record.parentSessionId,
      hostKeyId: record.hostKeyId,
      remoteUser: record.remoteUser,
      alias: record.alias,
    }));
    const chainDigest = sha256Hex(canonicalJson(chainView));

    const attestation = {
      format: 'dst-restricted-signing-proxy/1',
      purpose,
      payload,
      payloadHash,
      chain: chainView,
      chainDigest,
      signerKeyId: leaf.hostKeyId,
      issuedAt,
      nonce,
    };

    // 被签名的规范化消息（verifyAttestation 按同一结构重建）。
    const signedMessage = canonicalJson({
      format: attestation.format,
      purpose: attestation.purpose,
      payloadHash,
      chainDigest,
      signerKeyId: attestation.signerKeyId,
      issuedAt,
      nonce,
    });

    let signature;
    try {
      signature = await this._signer({
        message: signedMessage,
        attestation,
        chain: chainView,
        leaf: this.#publicRecord(leaf),
        directory: this._directory,
      });
    } catch (error) {
      if (error instanceof SigningProxyError) throw error;
      throw new SigningProxyError(
        ERROR_CODES.SIGNING_FAILED,
        `签名器执行失败: ${error?.message ?? error}`,
        { cause: String(error) },
      );
    }
    if (typeof signature !== 'string' || signature.length === 0) {
      throw new SigningProxyError(
        ERROR_CODES.SIGNING_FAILED,
        '签名器必须返回非空字符串签名',
      );
    }

    return Object.freeze({ ...attestation, signature, signedMessage });
  }

  // ---- 内部实现 -------------------------------------------------------

  #createHandle(record) {
    const ready = record.deferred.promise.then(() => this.#publicRecord(record));
    return {
      sessionId: record.sessionId,
      get status() {
        return record.status;
      },
      ready,
      snapshot: () => this.#publicRecord(record),
      disconnect: (reason) => this.disconnect(record.sessionId, { reason }),
    };
  }

  #publicRecord(record) {
    return Object.freeze({
      sessionId: record.sessionId,
      parentSessionId: record.parentSessionId,
      hostKeyId: record.hostKeyId,
      remoteUser: record.remoteUser,
      alias: record.alias,
      depth: record.depth,
      status: record.status,
      reason: record.reason,
      createdAt: toIso(record.createdAt),
      confirmedAt: toIso(record.confirmedAt),
      settledAt: toIso(record.settledAt),
      disconnectedAt: toIso(record.disconnectedAt),
    });
  }

  #snapshotForVerifier(record) {
    return Object.freeze({
      sessionId: record.sessionId,
      parentSessionId: record.parentSessionId,
      hostKeyId: record.hostKeyId,
      remoteUser: record.remoteUser,
      alias: record.alias,
    });
  }

  _requireRecord(sessionId) {
    const record = this._records.get(sessionId);
    if (!record) {
      throw new SigningProxyError(
        ERROR_CODES.UNKNOWN_SESSION,
        `未知会话绑定: ${sessionId}`,
        { sessionId },
      );
    }
    return record;
  }

  /** 沿父会话指针构造根 -> 叶链路，带环检测。 */
  _chainOf(leaf) {
    const chain = [];
    const seen = new Set();
    let current = leaf;
    while (current) {
      if (seen.has(current.sessionId)) {
        throw new SigningProxyError(
          ERROR_CODES.POLICY_DENIED,
          `父会话链存在环: ${current.sessionId}`,
        );
      }
      seen.add(current.sessionId);
      chain.unshift(current);
      if (current.parentSessionId === null) break;
      const parent = this._records.get(current.parentSessionId);
      if (!parent) {
        throw new SigningProxyError(
          ERROR_CODES.UNKNOWN_PARENT,
          `绑定 ${current.sessionId} 的父会话 ${current.parentSessionId} 缺失`,
        );
      }
      current = parent;
    }
    return chain;
  }

  /** 返回最近的已失败/断开祖先记录（无则 null）。 */
  #findBrokenAncestor(record) {
    let parentId = record.parentSessionId;
    while (parentId !== null) {
      const parent = this._records.get(parentId);
      if (!parent) break;
      if (parent.status === 'rejected' || parent.status === 'broken') {
        return parent;
      }
      parentId = parent.parentSessionId;
    }
    return null;
  }

  _startVerification(record) {
    /** @type {unknown} */
    let outcome;
    try {
      outcome = this._verifyBinding(this.#snapshotForVerifier(record), {
        model: this,
      });
    } catch (error) {
      this._failRecord(
        record,
        ERROR_CODES.VERIFICATION_FAILED,
        `验证回调同步抛出异常: ${error?.message ?? error}`,
        { cause: String(error) },
      );
      return;
    }

    Promise.resolve(outcome).then(
      (verdict) => this._acceptVerdict(record, verdict),
      (error) =>
        this._failRecord(
          record,
          ERROR_CODES.VERIFICATION_FAILED,
          `验证回调以拒绝结束: ${error?.message ?? error}`,
          { cause: String(error) },
        ),
    );
  }

  _acceptVerdict(record, verdict) {
    // 乱序回包到达时，节点可能已被祖先断链/显式断开终结，迟到结论一律忽略。
    if (record.status !== 'pending') return;

    const approved =
      verdict === true ||
      (verdict !== null &&
        typeof verdict === 'object' &&
        /** @type {{ok?: unknown}} */ (verdict).ok === true);

    if (approved) {
      record.status = 'confirmed';
      record.confirmedAt = this._clock();
      record.settledAt = record.confirmedAt;
      record.deferred.resolve(this.#publicRecord(record));
      return;
    }

    const reason =
      verdict !== null &&
      typeof verdict === 'object' &&
      typeof /** @type {{reason?: unknown}} */ (verdict).reason === 'string'
        ? /** @type {{reason: string}} */ (verdict).reason
        : '验证回包未给出通过结论';
    this._failRecord(
      record,
      ERROR_CODES.VERIFICATION_REJECTED,
      `绑定 ${record.sessionId} 验证未通过: ${reason}`,
      { verdict: typeof verdict === 'object' ? verdict : { value: verdict } },
    );
  }

  /** 把节点自身置为 rejected，并把所有后代置为 broken。 */
  _failRecord(record, code, message, details = {}) {
    if (record.status !== 'pending') return;
    const error = new SigningProxyError(code, message, {
      sessionId: record.sessionId,
      ...details,
    });
    record.status = 'rejected';
    record.error = error;
    record.reason = message;
    record.settledAt = this._clock();
    record.deferred.reject(error);
    this._breakDescendants(record, `祖先绑定 ${record.sessionId} 失败 (${code})`);
  }

  /** 把一个节点置为 broken（可从 pending 或 confirmed 转入）。 */
  _breakBinding(record, reason, causedBy) {
    if (record.status === 'broken' || record.status === 'rejected') return;
    const error = new SigningProxyError(
      ERROR_CODES.CHAIN_BROKEN,
      `绑定 ${record.sessionId} 已断开: ${reason}`,
      { sessionId: record.sessionId, causedBy: causedBy ?? null },
    );
    if (record.status === 'pending') {
      record.deferred.reject(error);
    }
    record.status = 'broken';
    record.error = error;
    record.reason = reason;
    record.disconnectedAt = this._clock();
  }

  _breakDescendants(parent, reason) {
    for (const childId of this._children.get(parent.sessionId) ?? []) {
      const child = this._records.get(childId);
      if (!child) continue;
      this._breakBinding(child, reason, parent.sessionId);
      this._breakDescendants(child, reason);
    }
  }
}

/** 结构化克隆策略等纯数据；环境支持 structuredClone（Node 24 内置）。 */
function structuredCloneSafe(value) {
  return structuredClone(value);
}

/** 便捷工厂。 */
export function createSigningProxy(options) {
  return new SigningProxyModel(options);
}
