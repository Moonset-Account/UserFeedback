import { KIND_IDS } from './config.js';

function emptyTotals() {
  const t = {};
  for (const id of KIND_IDS) t[id] = { count: 0, decodedBytes: 0 };
  return t;
}

/**
 * 集中保存两个环境（主文档 / 工作线程）的真实响应记录。
 *
 * 规则：
 *  - 分类总次数与解码字节只做累计，任何后续动作（包括 worker.terminate()）
 *    都不会回滚已计入的贡献；
 *  - 原始计时条目按 FIFO 滚动，最多保留 maxPerWave * 2 条
 *    （主文档、工作线程各自每波最多 maxPerWave 个请求）；
 *  - 同一 URL 的重复响应各自独立计数，绝不按地址去重；
 *  - 每波结束保存一份累计值深拷贝快照，之后的累计变化不会改写历史。
 */
export class ResourceStore {
  constructor(maxPerWave) {
    this.maxPerWave = maxPerWave;
    this.totals = emptyTotals();
    this.rawEntries = [];
    this.waveHistory = [];
  }

  setMaxPerWave(k) {
    this.maxPerWave = k;
    this._enforceCap();
  }

  get rawCap() {
    return this.maxPerWave * 2;
  }

  addEntry(record) {
    const bucket = this.totals[record.kind];
    bucket.count += 1;
    bucket.decodedBytes += Number.isFinite(record.decodedBodySize)
      ? record.decodedBodySize
      : 0;
    this.rawEntries.push(record);
    this._enforceCap();
  }

  addEntries(records) {
    for (const r of records) this.addEntry(r);
  }

  _enforceCap() {
    const cap = this.rawCap;
    if (this.rawEntries.length > cap) {
      this.rawEntries.splice(0, this.rawEntries.length - cap);
    }
  }

  /** 每波结束调用：冻结截至该波的累计值 */
  snapshotWave(waveNo, itemCountInWave) {
    const cumulative = JSON.parse(JSON.stringify(this.totals));
    const snapshot = {
      wave: waveNo,
      itemCountInWave,
      cumulative,
      rawRetained: this.rawEntries.length,
      recordedAt: Date.now(),
    };
    this.waveHistory.push(snapshot);
    return snapshot;
  }

  get grandTotal() {
    let count = 0;
    let decodedBytes = 0;
    for (const id of KIND_IDS) {
      count += this.totals[id].count;
      decodedBytes += this.totals[id].decodedBytes;
    }
    return { count, decodedBytes };
  }
}
