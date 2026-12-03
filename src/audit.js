import { canonicalJson, isoFromMs, sha256Hex } from './util.js';

const GENESIS_HASH = '0'.repeat(64);

/**
 * 只追加、带哈希链的审计日志。
 * 每条记录包含 seq / id / at / kind / details / prevHash / hash；
 * hash = sha256(规范化(seq,id,at,kind,details))，并链接前一条 hash。
 * 任何事后篡改都会被 verifyChain 发现。审计内容绝不包含挑战码明文或哈希以外的秘密。
 */
export class AuditLog {
  constructor(clock = () => Date.now()) {
    this.clock = clock;
    /** @type {Array<Record<string, unknown>>} */
    this.entries = [];
  }

  append(kind, details = {}) {
    const seq = this.entries.length + 1;
    const id = `audit-${seq}-${sha256Hex(`${kind}:${seq}:${this.entries.length}`).slice(0, 12)}`;
    const at = isoFromMs(this.clock());
    // 深拷贝，避免调用方后续修改事件对象污染审计证据
    const frozenDetails = structuredClone(details);
    const prevHash = this.entries.length === 0 ? GENESIS_HASH : this.entries[this.entries.length - 1].hash;
    const hash = sha256Hex(canonicalJson({ seq, id, at, kind, details: frozenDetails }));
    const entry = { seq, id, at, kind, details: frozenDetails, prevHash, hash };
    this.entries.push(entry);
    return this.cloneEntry(entry);
  }

  /** 校验整条哈希链与每条记录的内容哈希。 */
  verifyChain() {
    let previousHash = GENESIS_HASH;
    for (const entry of this.entries) {
      const expectedHash = sha256Hex(
        canonicalJson({
          seq: entry.seq,
          id: entry.id,
          at: entry.at,
          kind: entry.kind,
          details: entry.details,
        }),
      );
      if (entry.prevHash !== previousHash || entry.hash !== expectedHash) {
        return {
          ok: false,
          brokenSeq: entry.seq,
          entryId: entry.id,
          reason: entry.prevHash !== previousHash ? 'PREV_HASH_MISMATCH' : 'CONTENT_HASH_MISMATCH',
        };
      }
      previousHash = entry.hash;
    }
    return { ok: true, entries: this.entries.length };
  }

  /**
   * 按条件查询审计记录（返回深拷贝）。
   * 支持 kind / challengeId / alias（匹配 alias、subjectAddress、rootAlias）/
   * eventVersion / eventType。
   */
  query(filter = {}) {
    return this.entries
      .filter((entry) => {
        const d = entry.details ?? {};
        if (filter.kind !== undefined && entry.kind !== filter.kind) return false;
        if (filter.challengeId !== undefined && d.challengeId !== filter.challengeId) return false;
        if (filter.eventVersion !== undefined && d.eventVersion !== filter.eventVersion) return false;
        if (filter.eventType !== undefined && d.eventType !== filter.eventType) return false;
        if (filter.alias !== undefined) {
          const candidates = [d.alias, d.subjectAddress, d.rootAlias, d.eventAlias];
          if (!candidates.some((v) => typeof v === 'string' && v.toLowerCase() === String(filter.alias).toLowerCase())) {
            return false;
          }
        }
        return true;
      })
      .map((entry) => this.cloneEntry(entry));
  }

  size() {
    return this.entries.length;
  }

  cloneEntry(entry) {
    return structuredClone(entry);
  }

  toJSON() {
    return structuredClone(this.entries);
  }
}
