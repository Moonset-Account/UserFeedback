import { AuditLog } from './audit.js';
import {
  Reason,
  ReasonMessage,
  computeBinding,
  createGraphState,
  analyzeReachability,
} from './graph.js';
import {
  generateNumericCode,
  hashChallengeCode,
  newId,
  normalizeAddress,
  resolveEpochMs,
  sameChallengeCodeHash,
  isoFromMs,
} from './util.js';

/** 调用方输入本身有误（非业务判定拒绝）时抛出。 */
export class VerifierError extends Error {
  constructor(code, message, details = {}) {
    super(message);
    this.name = 'VerifierError';
    this.code = code;
    this.details = details;
  }
}

const ACTIVE_STATUS = 'issued';

function failure(code, extra = {}) {
  return {
    ok: false,
    code,
    message: ReasonMessage[code] ?? code,
    ...extra,
  };
}

/**
 * 邮件别名登录因素验证器。
 *
 * 生命周期：
 *   1. 构造时注入受管域、别名转发图、最终邮箱的已验证主体、别名分配关系，
 *      以及可选的版本化变更事件流（按版本顺序重放）。
 *   2. createChallenge：对根别名做可达性与主体一致性判定；全部通过才签发
 *      绑定“发起时可达子图”快照的挑战（挑战码仅在返回值中明文出现一次）。
 *   3. applyEvent：应用有版本号的变更事件；凡命中某活动挑战绑定闭包的
 *      相关变更（改投/换人/终点主体变更），立即把该挑战置为 invalidated，
 *      即使图随后改回也不会复活。无关分支事件不触碰任何挑战。
 *   4. submitResponse：校验挑战状态、有效期、挑战码，并再次核对当前分配
 *      主体与绑定哈希；全部通过才产出可交给账号系统的验证结论。
 *
 * 所有状态变化都写入哈希链审计日志，审计方可按别名/挑战/版本检索变更依据。
 */
export class AliasFactorVerifier {
  /**
   * @param {object} options
   * @param {string[]} [options.domains] 受管（组织自有）邮件域；目标域不在其中即外部目的地
   * @param {Record<string, string[]|{forwards:string[]}>|{edges:Array}} [options.graph] 别名转发图
   * @param {Record<string, string|{principalId:string, verified?:boolean}>} [options.endpoints] 最终邮箱 -> 已验证主体
   * @param {Record<string,string>} [options.assignments] 别名当前分配主体（“换人”关系）
   * @param {Array<object>} [options.events] 初始版本化变更事件，按版本严格递增重放
   * @param {number} [options.baseVersion=0] 基础图对应的事件版本
   * @param {() => number} [options.now] 时钟注入（返回 epoch 毫秒），测试用
   * @param {number} [options.challengeTtlMs=600000] 挑战有效期
   * @param {number} [options.maxAttempts=5] 单个挑战最大错误回包次数
   * @param {number} [options.codeLength=6] 默认数字挑战码位数
   */
  constructor(options = {}) {
    this.clock = typeof options.now === 'function' ? options.now : () => Date.now();
    this.ttlMs = Number.isFinite(options.challengeTtlMs) ? options.challengeTtlMs : 10 * 60 * 1000;
    this.maxAttempts = Number.isInteger(options.maxAttempts) && options.maxAttempts > 0
      ? options.maxAttempts
      : 5;
    this.codeLength = Number.isInteger(options.codeLength) && options.codeLength > 0
      ? options.codeLength
      : 6;

    this.state = createGraphState({
      domains: options.domains ?? [],
      graph: options.graph ?? {},
      endpoints: options.endpoints ?? {},
      assignments: options.assignments ?? {},
    });

    this.baseVersion = Number.isInteger(options.baseVersion) ? options.baseVersion : 0;
    this.currentVersion = this.baseVersion;
    /** @type {Map<string, object>} */
    this.challenges = new Map();
    this.audit = new AuditLog(this.clock);

    this.audit.append('verifier.initialized', {
      domains: [...this.state.domains].sort(),
      baseVersion: this.baseVersion,
      graphAliasCount: this.state.nodes.size,
      verifiedEndpointCount: this.state.principals.size,
      assignmentCount: this.state.assignments.size,
      challengeTtlMs: this.ttlMs,
      maxAttempts: this.maxAttempts,
    });

    if (options.events !== undefined) {
      if (!Array.isArray(options.events)) {
        throw new VerifierError(Reason.INVALID_EVENT, 'options.events 必须是事件数组');
      }
      for (const event of options.events) {
        this.applyEvent(event);
      }
    }
  }

  // ---------------------------------------------------------------- 预检

  /**
   * 只做发起条件判定，不创建挑战、不写挑战记录（仍可写 denied 审计）。
   * 返回 `{ ok, code?, analysis, principalId? }`。
   */
  preflight({ alias, principalId } = {}) {
    let root;
    try {
      root = normalizeAddress(alias);
    } catch {
      return failure(Reason.INVALID_REQUEST, { detail: 'alias 必须是非空字符串' });
    }
    if (typeof principalId !== 'string' || principalId.trim() === '') {
      return failure(Reason.INVALID_REQUEST, { detail: 'principalId 必须是非空字符串' });
    }
    const applicant = principalId.trim();

    const analysis = analyzeReachability(root, this.state);

    if (!analysis.eligible) {
      return failure(analysis.primaryCode ?? Reason.UNVERIFIED_ENDPOINT, {
        analysis: this.serializeAnalysis(analysis),
        findings: analysis.findings,
      });
    }

    const solePrincipal = analysis.principalIds[0];
    if (solePrincipal !== applicant) {
      return failure(Reason.APPLICANT_MISMATCH, {
        analysis: this.serializeAnalysis(analysis),
        endpointPrincipals: analysis.principalIds,
        applicantPrincipal: applicant,
      });
    }

    const assigned = this.state.assignments.get(analysis.root);
    if (assigned !== undefined && assigned !== null && assigned !== applicant) {
      return failure(Reason.ALIAS_ASSIGNED_TO_OTHER, {
        alias: analysis.root,
        assignedPrincipal: assigned,
        applicantPrincipal: applicant,
      });
    }

    return {
      ok: true,
      alias: analysis.root,
      principalId: applicant,
      analysis: this.serializeAnalysis(analysis),
    };
  }

  /** 供调用方查看任意别名当前的可达性分析（不产生副作用）。 */
  inspectAlias(alias) {
    const analysis = analyzeReachability(alias, this.state);
    return {
      alias: analysis.root,
      eligible: analysis.eligible,
      code: analysis.primaryCode,
      ...this.serializeAnalysis(analysis),
    };
  }

  // ---------------------------------------------------------------- 发起挑战

  /**
   * 为别名登记登录因素发起挑战。
   *
   * @param {object} input
   * @param {string} input.alias 要登记的团队别名
   * @param {string} input.principalId 申请主体（账号）
   * @param {string} [input.code] 注入挑战码（仅测试/本地模拟投递用）
   * @param {string} [input.challengeId] 注入挑战 id（测试用）
   * @param {number|Date|string} [input.now] 时间注入
   * @param {number} [input.ttlMs] 本次挑战有效期
   * @param {number} [input.maxAttempts] 本次最大错误次数
   * @returns {{ok:true, challenge:object} | {ok:false, code:string, message:string}}
   */
  createChallenge(input = {}) {
    const pre = this.preflight(input);
    if (!pre.ok) {
      this.audit.append('challenge.denied', {
        alias: safeNormalize(input.alias),
        applicantPrincipal: typeof input.principalId === 'string' ? input.principalId : null,
        code: pre.code,
        findings: pre.findings ?? [],
      });
      return pre;
    }

    const now = resolveEpochMs(input.now, this.clock);
    const ttlMs = Number.isFinite(input.ttlMs) ? input.ttlMs : this.ttlMs;
    const expiresAt = now + ttlMs;
    const code = typeof input.code === 'string' && input.code.length > 0
      ? input.code
      : generateNumericCode(this.codeLength);
    const challengeId = typeof input.challengeId === 'string' && input.challengeId
      ? input.challengeId
      : newId('chg');

    const analysis = analyzeReachability(pre.alias, this.state);
    const { binding, bindingHash } = computeBinding(analysis, this.state, {
      applicantPrincipal: pre.principalId,
      graphVersion: this.currentVersion,
    });

    const challenge = {
      challengeId,
      codeHash: hashChallengeCode(code),
      rootAlias: analysis.root,
      applicantPrincipal: pre.principalId,
      status: ACTIVE_STATUS,
      issuedAt: now,
      expiresAt,
      ttlMs,
      attempts: 0,
      maxAttempts: Number.isInteger(input.maxAttempts) && input.maxAttempts > 0
        ? input.maxAttempts
        : this.maxAttempts,
      graphVersionAtIssue: this.currentVersion,
      binding: {
        ...binding,
        bindingHash,
        reachableAliases: analysis.reachableAliases,
        reachableEndpoints: analysis.reachableEndpoints,
      },
      invalidation: null,
      completedAt: null,
      completion: null,
    };

    this.challenges.set(challengeId, challenge);

    this.audit.append('challenge.issued', {
      challengeId,
      alias: challenge.rootAlias,
      principalId: challenge.applicantPrincipal,
      graphVersion: this.currentVersion,
      bindingHash,
      ttlMs,
      expiresAt: isoFromMs(expiresAt),
    });

    return {
      ok: true,
      challenge: this.toChallengeView(challenge, { includeCode: true, code }),
    };
  }

  // ---------------------------------------------------------------- 版本化事件

  /**
   * 应用一条版本化变更事件。版本必须严格大于当前版本（允许跳号）。
   *
   * 支持事件：
   *   { type:'alias.forwarding.updated', version, alias, forwards:string[], id?, actor?, reason? }
   *   { type:'alias.assigned',            version, alias, toPrincipal:string, fromPrincipal?, id?, actor?, reason? }
   *   { type:'endpoint.verified',         version, address, principalId:string, verified?, id?, actor?, reason? }
   *
   * @returns {{ok:true, version:number, auditSeq:number, invalidatedChallengeIds:string[]}}
   * @throws {VerifierError} 事件结构非法或版本冲突
   */
  applyEvent(event) {
    if (!event || typeof event !== 'object' || Array.isArray(event)) {
      throw new VerifierError(Reason.INVALID_EVENT, '事件必须是对象');
    }
    const version = event.version;
    if (!Number.isInteger(version) || version <= 0) {
      throw new VerifierError(Reason.INVALID_EVENT, 'event.version 必须是正整数', { version });
    }
    if (version <= this.currentVersion) {
      throw new VerifierError(
        Reason.EVENT_VERSION_CONFLICT,
        `事件版本 ${version} 不大于当前版本 ${this.currentVersion}（事件须按版本严格递增）`,
        { version, currentVersion: this.currentVersion },
      );
    }

    const { type } = event;
    let subjectAddress;
    const before = {};
    const after = {};

    if (type === 'alias.forwarding.updated') {
      const alias = requireNonEmptyString(event.alias, 'event.alias');
      subjectAddress = normalizeAddress(alias);
      if (!Array.isArray(event.forwards)) {
        throw new VerifierError(Reason.INVALID_EVENT, 'alias.forwarding.updated 需要 forwards 数组');
      }
      const forwards = event.forwards.map((target) => normalizeAddress(target));
      const previous = this.state.nodes.get(subjectAddress);
      before.node = previous ? { forwards: [...previous.forwards] } : null;
      this.state.nodes.set(subjectAddress, { forwards });
      after.node = { forwards: [...forwards] };
    } else if (type === 'alias.assigned') {
      const alias = requireNonEmptyString(event.alias, 'event.alias');
      subjectAddress = normalizeAddress(alias);
      const toPrincipal = requireNonEmptyString(event.toPrincipal, 'event.toPrincipal');
      before.assignment = this.state.assignments.get(subjectAddress) ?? null;
      this.state.assignments.set(subjectAddress, toPrincipal);
      after.assignment = toPrincipal;
    } else if (type === 'endpoint.verified') {
      const address = requireNonEmptyString(event.address, 'event.address');
      subjectAddress = normalizeAddress(address);
      const principalId = requireNonEmptyString(event.principalId, 'event.principalId');
      const verified = event.verified !== false;
      before.endpoint = this.state.principals.get(subjectAddress) ?? null;
      this.state.principals.set(subjectAddress, { principalId, verified });
      after.endpoint = { principalId, verified };
    } else {
      throw new VerifierError(Reason.INVALID_EVENT, `未知事件类型: ${String(type)}`, { type });
    }

    this.currentVersion = version;

    const auditEntry = this.audit.append('change.event.applied', {
      eventId: typeof event.id === 'string' ? event.id : null,
      eventVersion: version,
      eventType: type,
      actor: typeof event.actor === 'string' ? event.actor : null,
      reason: typeof event.reason === 'string' ? event.reason : null,
      subjectAddress,
      // 原始事件留档，作为审计方核对的变更依据（不含挑战码等秘密）
      event: structuredClone(event),
      before,
      after,
    });

    const invalidatedChallengeIds = [];
    for (const challenge of this.challenges.values()) {
      if (challenge.status !== ACTIVE_STATUS) {
        continue;
      }
      if (this.eventAffectsBinding(challenge.binding, event, subjectAddress)) {
        this.invalidateChallenge(challenge, {
          reason: 'RELATED_BINDING_CHANGE',
          eventVersion: version,
          eventId: typeof event.id === 'string' ? event.id : null,
          eventType: type,
        });
        invalidatedChallengeIds.push(challenge.challengeId);
      }
    }

    return {
      ok: true,
      version,
      auditSeq: auditEntry.seq,
      invalidatedChallengeIds,
    };
  }

  /** 顺序应用一批事件；任一事件抛错时，此前事件已生效（事件流语义）。 */
  applyEvents(events) {
    if (!Array.isArray(events)) {
      throw new VerifierError(Reason.INVALID_EVENT, 'applyEvents 需要事件数组');
    }
    return events.map((event) => this.applyEvent(event));
  }

  /**
   * 相关性判定：事件命中挑战发起时快照闭包内的地址才算相关。
   *  - 改投 / 换人事件的别名在 reachableAliases 中；
   *  - 终点主体变更事件的邮箱在 reachableEndpoints 中。
   * 闭包外（无关分支）的事件一律不影响该挑战。
   * 注意：只要事件命中即作废，不比较改前改后是否等价——
   * “改投后又改回”属于两次相关变更情节，旧挑战仍须重新验证。
   */
  eventAffectsBinding(binding, event, normalizedSubject) {
    if (event.type === 'alias.forwarding.updated' || event.type === 'alias.assigned') {
      const address = normalizedSubject ?? safeNormalize(event.alias);
      return Array.isArray(binding.reachableAliases) && binding.reachableAliases.includes(address);
    }
    if (event.type === 'endpoint.verified') {
      const address = normalizedSubject ?? safeNormalize(event.address);
      return Array.isArray(binding.reachableEndpoints) && binding.reachableEndpoints.includes(address);
    }
    return false;
  }

  invalidateChallenge(challenge, info, atMs = this.clock()) {
    challenge.status = 'invalidated';
    challenge.invalidation = {
      ...info,
      at: isoFromMs(atMs),
    };
    this.audit.append('challenge.invalidated', {
      challengeId: challenge.challengeId,
      alias: challenge.rootAlias,
      principalId: challenge.applicantPrincipal,
      reason: info.reason,
      eventVersion: info.eventVersion ?? null,
      eventId: info.eventId ?? null,
      eventType: info.eventType ?? null,
      at: challenge.invalidation.at,
    });
  }

  // ---------------------------------------------------------------- 回包完成

  /**
   * 提交挑战回包（挑战码由邮件投递链路送达别名可达终点；本验证器只负责校验）。
   *
   * @param {string} challengeId
   * @param {string} responseCode
   * @param {object} [options]
   * @param {number|Date|string} [options.now]
   * @returns {{ok:true, verification:object} | {ok:false, code:string, message:string}}
   */
  submitResponse(challengeId, responseCode, options = {}) {
    const now = resolveEpochMs(options.now, this.clock);
    const id = typeof challengeId === 'string' ? challengeId : String(challengeId);
    const challenge = this.challenges.get(id);

    if (!challenge) {
      this.audit.append('response.rejected', {
        challengeId: id,
        reason: Reason.CHALLENGE_NOT_FOUND,
        at: isoFromMs(now),
      });
      return failure(Reason.CHALLENGE_NOT_FOUND, { challengeId: id });
    }

    if (challenge.status === 'completed') {
      this.audit.append('response.rejected', {
        challengeId: id,
        alias: challenge.rootAlias,
        reason: Reason.CHALLENGE_ALREADY_COMPLETED,
        at: isoFromMs(now),
      });
      return failure(Reason.CHALLENGE_ALREADY_COMPLETED, { challengeId: id });
    }

    if (challenge.status === 'invalidated') {
      this.audit.append('response.rejected', {
        challengeId: id,
        alias: challenge.rootAlias,
        principalId: challenge.applicantPrincipal,
        reason: Reason.CHALLENGE_INVALIDATED,
        invalidation: challenge.invalidation,
        at: isoFromMs(now),
      });
      return failure(Reason.CHALLENGE_INVALIDATED, {
        challengeId: id,
        invalidation: challenge.invalidation,
      });
    }

    if (challenge.status === 'locked' || challenge.attempts >= challenge.maxAttempts) {
      this.audit.append('response.rejected', {
        challengeId: id,
        alias: challenge.rootAlias,
        reason: Reason.CHALLENGE_LOCKED,
        attempts: challenge.attempts,
        at: isoFromMs(now),
      });
      return failure(Reason.CHALLENGE_LOCKED, {
        challengeId: id,
        attempts: challenge.attempts,
        maxAttempts: challenge.maxAttempts,
      });
    }

    if (now > challenge.expiresAt) {
      challenge.status = 'expired';
      this.audit.append('challenge.expired', {
        challengeId: id,
        alias: challenge.rootAlias,
        principalId: challenge.applicantPrincipal,
        expiresAt: isoFromMs(challenge.expiresAt),
        at: isoFromMs(now),
      });
      this.audit.append('response.rejected', {
        challengeId: id,
        alias: challenge.rootAlias,
        reason: Reason.CHALLENGE_EXPIRED,
        at: isoFromMs(now),
      });
      return failure(Reason.CHALLENGE_EXPIRED, { challengeId: id, expiresAt: challenge.expiresAt });
    }

    if (!sameChallengeCodeHash(challenge.codeHash, responseCode)) {
      challenge.attempts += 1;
      const locked = challenge.attempts >= challenge.maxAttempts;
      if (locked) {
        challenge.status = 'locked';
        this.audit.append('challenge.locked', {
          challengeId: id,
          alias: challenge.rootAlias,
          attempts: challenge.attempts,
          maxAttempts: challenge.maxAttempts,
          at: isoFromMs(now),
        });
      }
      this.audit.append('response.rejected', {
        challengeId: id,
        alias: challenge.rootAlias,
        reason: locked ? Reason.CHALLENGE_LOCKED : Reason.CODE_MISMATCH,
        attempts: challenge.attempts,
        at: isoFromMs(now),
      });
      return failure(locked ? Reason.CHALLENGE_LOCKED : Reason.CODE_MISMATCH, {
        challengeId: id,
        attempts: challenge.attempts,
        maxAttempts: challenge.maxAttempts,
      });
    }

    // 挑战码正确后，仍须确认旧绑定在当前状态下依然成立。
    // 第一道：别名当前分配主体必须仍是发起时的申请人（“再次分配给另一主体”）。
    const currentAssignment = this.state.assignments.get(challenge.rootAlias) ?? null;
    if (currentAssignment !== null && currentAssignment !== challenge.applicantPrincipal) {
      this.invalidateChallenge(challenge, {
        reason: 'PRINCIPAL_REASSIGNED',
        eventVersion: null,
        eventId: null,
        eventType: 'alias.assigned',
      }, now);
      this.audit.append('response.rejected', {
        challengeId: id,
        alias: challenge.rootAlias,
        reason: Reason.ALIAS_REASSIGNED,
        boundPrincipal: challenge.applicantPrincipal,
        currentPrincipal: currentAssignment,
        at: isoFromMs(now),
      });
      return failure(Reason.ALIAS_REASSIGNED, {
        challengeId: id,
        boundPrincipal: challenge.applicantPrincipal,
        currentPrincipal: currentAssignment,
      });
    }

    // 第二道：重新计算当前可达子图并与发起快照哈希比对（防御纵深；
    // 相关事件通常已在 applyEvent 阶段把挑战置为 invalidated）。
    const currentAnalysis = analyzeReachability(challenge.rootAlias, this.state);
    if (!currentAnalysis.eligible) {
      this.invalidateChallenge(challenge, {
        reason: 'CURRENT_GRAPH_INELIGIBLE',
        eventVersion: this.currentVersion,
        eventId: null,
        eventType: null,
      }, now);
      this.audit.append('response.rejected', {
        challengeId: id,
        alias: challenge.rootAlias,
        reason: Reason.GRAPH_INELIGIBLE_NOW,
        currentCode: currentAnalysis.primaryCode,
        at: isoFromMs(now),
      });
      return failure(Reason.GRAPH_INELIGIBLE_NOW, {
        challengeId: id,
        currentCode: currentAnalysis.primaryCode,
        findings: currentAnalysis.findings,
      });
    }

    const { bindingHash } = computeBinding(currentAnalysis, this.state, {
      applicantPrincipal: challenge.applicantPrincipal,
      graphVersion: challenge.binding.graphVersion,
    });
    if (bindingHash !== challenge.binding.bindingHash) {
      this.invalidateChallenge(challenge, {
        reason: 'BINDING_SNAPSHOT_DRIFT',
        eventVersion: this.currentVersion,
        eventId: null,
        eventType: null,
      }, now);
      this.audit.append('response.rejected', {
        challengeId: id,
        alias: challenge.rootAlias,
        reason: Reason.BINDING_DRIFT,
        boundHash: challenge.binding.bindingHash,
        currentHash: bindingHash,
        at: isoFromMs(now),
      });
      return failure(Reason.BINDING_DRIFT, {
        challengeId: id,
        boundHash: challenge.binding.bindingHash,
        currentHash: bindingHash,
      });
    }

    // 全部通过：单次有效，完成绑定并产出验证结论。
    const grantId = newId('grant');
    challenge.status = 'completed';
    challenge.completedAt = now;
    challenge.completion = {
      grantId,
      at: isoFromMs(now),
      bindingHash: challenge.binding.bindingHash,
      graphVersionAtIssue: challenge.graphVersionAtIssue,
    };

    this.audit.append('challenge.completed', {
      challengeId: id,
      grantId,
      alias: challenge.rootAlias,
      principalId: challenge.applicantPrincipal,
      bindingHash: challenge.binding.bindingHash,
      graphVersion: challenge.graphVersionAtIssue,
      at: isoFromMs(now),
    });

    return {
      ok: true,
      verification: {
        grantId,
        factorType: 'email-alias',
        alias: challenge.rootAlias,
        principalId: challenge.applicantPrincipal,
        challengeId: challenge.challengeId,
        boundGraphVersion: challenge.graphVersionAtIssue,
        bindingHash: challenge.binding.bindingHash,
        completedAt: isoFromMs(now),
      },
    };
  }

  /** 把所有已过有效期的 issued 挑战置为 expired（可由定时任务调用）。 */
  sweepExpired(nowInput) {
    const now = resolveEpochMs(nowInput, this.clock);
    const expired = [];
    for (const challenge of this.challenges.values()) {
      if (challenge.status === ACTIVE_STATUS && now > challenge.expiresAt) {
        challenge.status = 'expired';
        this.audit.append('challenge.expired', {
          challengeId: challenge.challengeId,
          alias: challenge.rootAlias,
          principalId: challenge.applicantPrincipal,
          expiresAt: isoFromMs(challenge.expiresAt),
          at: isoFromMs(now),
        });
        expired.push(challenge.challengeId);
      }
    }
    return { ok: true, expiredChallengeIds: expired };
  }

  // ---------------------------------------------------------------- 查询与审计

  getChallenge(challengeId) {
    const challenge = this.challenges.get(challengeId);
    return challenge ? this.toChallengeView(challenge) : null;
  }

  listChallenges(filter = {}) {
    return [...this.challenges.values()]
      .filter((ch) => {
        if (filter.alias !== undefined && ch.rootAlias !== normalizeAddress(filter.alias)) return false;
        if (filter.status !== undefined && ch.status !== filter.status) return false;
        if (filter.principalId !== undefined && ch.applicantPrincipal !== filter.principalId) return false;
        return true;
      })
      .sort((a, b) => a.issuedAt - b.issuedAt)
      .map((ch) => this.toChallengeView(ch));
  }

  getAuditLog(filter) {
    return this.audit.query(filter ?? {});
  }

  verifyAuditChain() {
    return this.audit.verifyChain();
  }

  /**
   * 为审计方汇总某个别名的完整变更依据：
   * 当前路由/分配、与该别名可达闭包相关的全部版本事件
   * （别名自身的改投/换人，以及其转发终点的主体变更；
   * 地址集合取“当前可达子图 + 该别名历次挑战绑定快照”的并集，
   * 因此换人改投后新终点的验证事件也在证据范围内）、
   * 相关挑战生命周期记录与审计链校验结果。
   */
  getChangeEvidence(alias) {
    const root = normalizeAddress(alias);

    const relatedAddresses = new Set([root]);
    const currentAnalysis = analyzeReachability(root, this.state);
    for (const item of currentAnalysis.reachableAliases) {
      relatedAddresses.add(item);
    }
    for (const endpoint of currentAnalysis.reachableEndpoints) {
      relatedAddresses.add(endpoint.address);
    }
    for (const challenge of this.challenges.values()) {
      if (challenge.rootAlias !== root) {
        continue;
      }
      for (const item of challenge.binding.reachableAliases ?? []) {
        relatedAddresses.add(item);
      }
      for (const endpoint of challenge.binding.reachableEndpoints ?? []) {
        relatedAddresses.add(endpoint.address);
      }
    }

    const changeEntries = this.audit.query({ kind: 'change.event.applied' }).filter((entry) => {
      const details = entry.details ?? {};
      if (details.subjectAddress && relatedAddresses.has(details.subjectAddress)) {
        return true;
      }
      const event = details.event ?? {};
      const addressed = safeNormalize(event.alias ?? event.address);
      return addressed !== null && relatedAddresses.has(addressed);
    });

    const challengeViews = this.listChallenges({ alias: root });
    const challengeAudit = this.audit.query({ alias: root }).filter(
      (entry) => entry.kind !== 'change.event.applied',
    );
    return {
      alias: root,
      relatedAddresses: [...relatedAddresses].sort(),
      current: {
        forwards: this.state.nodes.get(root)?.forwards ? [...this.state.nodes.get(root).forwards] : null,
        assignedPrincipal: this.state.assignments.get(root) ?? null,
        existsAsAliasNode: this.state.nodes.has(root),
      },
      changeEvents: changeEntries,
      challenges: challengeViews,
      relatedAuditEntries: challengeAudit,
      auditChain: this.audit.verifyChain(),
    };
  }

  // ---------------------------------------------------------------- 内部工具

  toChallengeView(challenge, { includeCode = false, code = null } = {}) {
    const view = structuredClone(challenge);
    delete view.codeHash;
    if (includeCode) {
      view.code = code; // 仅在 createChallenge 返回值中出现一次
    }
    return view;
  }

  serializeAnalysis(analysis) {
    return {
      root: analysis.root,
      eligible: analysis.eligible,
      primaryCode: analysis.primaryCode,
      reachableAliases: [...analysis.reachableAliases],
      reachableEndpoints: structuredClone(analysis.reachableEndpoints),
      principalIds: [...analysis.principalIds],
      findings: structuredClone(analysis.findings),
    };
  }
}

function requireNonEmptyString(value, field) {
  if (typeof value !== 'string' || value.trim() === '') {
    throw new VerifierError(Reason.INVALID_EVENT, `${field} 必须是非空字符串`, { field });
  }
  return value;
}

function safeNormalize(value) {
  try {
    return normalizeAddress(value);
  } catch {
    return typeof value === 'string' ? value.toLowerCase().trim() : null;
  }
}
