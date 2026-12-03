import { AliasFactorVerifier } from '../src/index.js';

/** 固定的合成时间起点（UTC），保证测试可复现。 */
export const FIXED_START_MS = Date.parse('2026-12-04T09:00:00.000Z');

/** 可手动推进的时钟，模拟交错事件与挑战过期。 */
export function createClock(startMs = FIXED_START_MS) {
  let current = typeof startMs === 'number' ? startMs : Date.parse(startMs);
  return {
    now: () => current,
    get value() {
      return current;
    },
    advance(ms) {
      current += ms;
      return current;
    },
    set(msOrIso) {
      current = typeof msOrIso === 'number' ? msOrIso : Date.parse(msOrIso);
      return current;
    },
  };
}

export const DOMAINS = ['team.example', 'corp.test'];

/**
 * 基础合成转发图：
 *  - `alias@team.example` 同时转发到 Alice 的两个已验证邮箱（同一主体）；
 *  - `branch@team.example` 是一条无关分支，终点 Carol；
 *  - `rr@team.example` 用于改投/改回场景，终点 Alice；
 *  - `hr@team.example` 用于换人场景，终点 Alice、分配给 p1-alice。
 * 另外预置各类边界别名（外部、空终点、未验证、环路、主体分裂）。
 */
export function baseGraph() {
  return {
    'alias@team.example': ['alice@team.example', 'alice-second@team.example'],
    'branch@team.example': ['carol@team.example'],
    'rr@team.example': ['alice@team.example'],
    'hr@team.example': ['alice@team.example'],
    // —— 边界负例 ——
    'external@team.example': ['alice@team.example', 'vendor@external-mail.example'],
    'empty@team.example': [],
    'ghost-chain@team.example': ['ghost@team.example'],
    'split@team.example': ['alice@team.example', 'bob@team.example'],
    'loop-a@team.example': ['loop-b@team.example'],
    'loop-b@team.example': ['loop-a@team.example'],
    'selfloop@team.example': ['selfloop@team.example'],
    'chain-empty@team.example': ['mid@team.example'],
    'mid@team.example': [],
  };
}

/** 最终邮箱 -> 已验证主体（合成数据，全部为本地虚构地址）。 */
export function baseEndpoints() {
  return {
    'alice@team.example': 'p1-alice',
    'alice-second@team.example': { principalId: 'p1-alice', verified: true },
    'bob@team.example': 'p2-bob',
    'carol@team.example': 'p3-carol',
  };
}

export function baseAssignments() {
  return {
    'alias@team.example': 'p1-alice',
    'branch@team.example': 'p3-carol',
    'rr@team.example': 'p1-alice',
    'hr@team.example': 'p1-alice',
    'split@team.example': 'p2-bob',
  };
}

/** 创建一个带固定时钟与合成数据的验证器。 */
export function createVerifier(overrides = {}) {
  const clock = createClock();
  const verifier = new AliasFactorVerifier({
    domains: DOMAINS,
    graph: baseGraph(),
    endpoints: baseEndpoints(),
    assignments: baseAssignments(),
    now: clock.now,
    challengeTtlMs: 10 * 60 * 1000,
    maxAttempts: 5,
    ...overrides,
  });
  return { verifier, clock };
}

/** 发起一个确定性挑战并返回 { result, code, challengeId }。 */
export function issueDeterministic(verifier, alias, principalId, code = '246810', options = {}) {
  const result = verifier.createChallenge({
    alias,
    principalId,
    code,
    challengeId: options.challengeId ?? `chg-test-${alias.replace(/[^a-z0-9]/gi, '-')}`,
    now: options.now,
    ttlMs: options.ttlMs,
  });
  if (!result.ok) {
    throw new Error(`预期发起成功但被拒绝: ${result.code} ${result.message}`);
  }
  return { result, code, challengeId: result.challenge.challengeId };
}
