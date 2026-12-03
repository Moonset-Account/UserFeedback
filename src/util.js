import { createHash, randomInt, randomUUID, timingSafeEqual } from 'node:crypto';

/**
 * 地址规范化：去空白、小写。所有图键与事件中的地址都经过同一规范化，
 * 避免 `Alice@Team.Example` 与 `alice@team.example` 被当成两个终点。
 */
export function normalizeAddress(address) {
  if (typeof address !== 'string') {
    throw new TypeError('地址必须是字符串');
  }
  const normalized = address.trim().toLowerCase();
  if (normalized.length === 0) {
    throw new TypeError('地址不能为空');
  }
  return normalized;
}

/** 取邮箱域名部分；无 `@` 的本地地址返回 null（按受管本地地址处理）。 */
export function domainOf(address) {
  const value = normalizeAddress(address);
  const at = value.lastIndexOf('@');
  return at === -1 ? null : value.slice(at + 1);
}

/**
 * 稳定序列化：对象键按字典序递归排序，数组保持顺序。
 * 用于绑定快照哈希与审计哈希链，保证同一语义图在不同插入顺序下哈希一致。
 */
export function canonicalJson(value) {
  return JSON.stringify(canonicalize(value));
}

function canonicalize(value) {
  if (Array.isArray(value)) {
    return value.map(canonicalize);
  }
  if (value !== null && typeof value === 'object') {
    return Object.keys(value)
      .sort()
      .reduce((acc, key) => {
        acc[key] = canonicalize(value[key]);
        return acc;
      }, {});
  }
  return value;
}

export function sha256Hex(text) {
  return createHash('sha256').update(text, 'utf8').digest('hex');
}

/** 挑战码只存哈希；加域分隔避免与其它哈希用途混淆。 */
export function hashChallengeCode(code) {
  return sha256Hex(`alias-factor-challenge-code:v1:${code}`);
}

/** 恒定时间比较两个挑战码哈希（均为 64 位 hex）。 */
export function sameChallengeCodeHash(storedHash, candidateCode) {
  if (typeof candidateCode !== 'string' || candidateCode.length === 0) {
    return false;
  }
  const candidate = Buffer.from(hashChallengeCode(candidateCode), 'hex');
  const stored = Buffer.from(storedHash, 'hex');
  if (candidate.length !== stored.length) {
    return false;
  }
  return timingSafeEqual(candidate, stored);
}

/** 生成默认 6 位数字挑战码（密码学随机）。 */
export function generateNumericCode(length = 6) {
  const max = 10 ** length;
  return String(randomInt(0, max)).padStart(length, '0');
}

export function newId(prefix) {
  return `${prefix}_${randomUUID()}`;
}

/** 把可能是 number | Date | undefined 的时间入参解析为 epoch 毫秒。 */
export function resolveEpochMs(value, clock) {
  if (value === undefined || value === null) {
    return clock();
  }
  if (value instanceof Date) {
    return value.getTime();
  }
  if (typeof value === 'number') {
    return value;
  }
  if (typeof value === 'string') {
    const ms = Date.parse(value);
    if (Number.isNaN(ms)) {
      throw new TypeError(`无法解析时间: ${value}`);
    }
    return ms;
  }
  throw new TypeError('时间参数必须是 number、Date 或 ISO 字符串');
}

export function isoFromMs(ms) {
  return new Date(ms).toISOString();
}
