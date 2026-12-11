// 本地领取台账：只保存核验所需的最小字段。
// 不保存 Cookie、Authorization、User-Agent 等与来源凭据核验无关的信息。

const MAX_RECORDS = 500;

export class Ledger {
  constructor() {
    this.records = [];
    this.seq = 0;
  }

  reset() {
    this.records = [];
    this.seq = 0;
  }

  add(entry) {
    this.seq += 1;
    const record = {
      seq: this.seq,
      at: entry.at,
      kind: entry.kind, // 'plate' | 'anonymous'
      endpointPath: entry.endpointPath,
      method: 'POST',
      claimId: entry.claimId ?? null,
      draftId: entry.draftId ?? null,
      seat: entry.seat ?? null,
      // 服务端实际观察到的 Referer 原始值；匿名端应为 null（头不存在）。
      referer: entry.referer === undefined ? null : entry.referer,
      refererPresent: Boolean(entry.referer)
    };
    this.records.push(record);
    if (this.records.length > MAX_RECORDS) {
      this.records.splice(0, this.records.length - MAX_RECORDS);
    }
    return record;
  }

  snapshot() {
    const counts = { total: this.records.length, plate: 0, anonymous: 0 };
    for (const r of this.records) counts[r.kind] = (counts[r.kind] || 0) + 1;
    return { counts, records: this.records.map((r) => ({ ...r })) };
  }
}
