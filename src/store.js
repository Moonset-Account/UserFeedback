// store.js —— 单窗口回执仓储 + 单调版别守卫
// 核心修复点：迟到的旧回执（试印，版别 1）不得把已成功的正式印（版别 2）
// 回退成“未发送”。比较键为 (版别, 全局序号) 的字典序：
//   1) 版别不同：正式印永远高于试印，与到达时间无关；
//   2) 版别相同：序号大的更新；
//   3) 同一回执重复到达（重连重取 / 重复提交）只做幂等合并，绝不回退。
// 回执保留三要素：版别(version/kind)、有效印章顺序(stamps)、原提交窗(windowId)。

const STATE_PREFIX = 'stamp:state:';
const CHANNEL_NAME = 'stamp:sync';

function rankKey(receipt) {
  // 版别为主、序号为辅；序号上限远低于 1e12，可安全合成数值比较
  return receipt.version * 1e12 + receipt.seq;
}

export class ReceiptStore {
  constructor(windowId) {
    this.windowId = windowId;
    this.storageKey = STATE_PREFIX + windowId;
    this.state = this.load();
    this.listeners = new Set();

    if (typeof BroadcastChannel !== 'undefined') {
      this.channel = new BroadcastChannel(CHANNEL_NAME);
      this.channel.onmessage = (e) => {
        if (e.data && e.data.type === 'receipt' && e.data.from !== this.windowId) {
          this.ingest(e.data.receipt, { remote: true });
        }
      };
    }
    // 跨窗实时同步只走 BroadcastChannel 单通道，避免与 storage 事件双路径重复入库；
    // localStorage 持久化仅用于本窗刷新后恢复，刷新时 app 会再向印厂拉取回执对账。
  }

  load() {
    try {
      return JSON.parse(localStorage.getItem(this.storageKey)) || { runs: {} };
    } catch {
      return { runs: {} };
    }
  }

  persist() {
    localStorage.setItem(this.storageKey, JSON.stringify(this.state));
  }

  subscribe(cb) {
    this.listeners.add(cb);
    return () => this.listeners.delete(cb);
  }

  notify() {
    for (const cb of this.listeners) {
      try { cb(this.state); } catch { /* 忽略监听器异常 */ }
    }
  }

  getRun(runId) {
    return this.state.runs[runId] || null;
  }

  // 返回 { accepted, headChanged, duplicate, ignored }
  ingest(receipt, { remote = false } = {}) {
    const result = { accepted: false, headChanged: false, duplicate: false, ignored: false };
    if (!receipt || !receipt.runId || !receipt.id) return result;

    const runId = receipt.runId;
    const run = this.state.runs[runId] || { receipts: [], headId: null, staleIgnored: 0 };
    const known = run.receipts.find((r) => r.id === receipt.id);

    if (known) {
      // 幂等重放：网络短断后重新取得同一回执，只合并不回退
      result.duplicate = true;
      Object.assign(known, receipt, { id: known.id });
      run.receipts = [...run.receipts].sort((a, b) => rankKey(a) - rankKey(b));
      this.state.runs[runId] = run;
      this.persist();
      this.notify();
      return result;
    }

    const head = run.receipts.find((r) => r.id === run.headId);
    if (head && rankKey(receipt) < rankKey(head)) {
      // 迟到的旧版回执：留档但不改变当前版别（按钮状态不回退）
      run.staleIgnored += 1;
      run.receipts = [...run.receipts, receipt].sort((a, b) => rankKey(a) - rankKey(b));
      result.ignored = true;
    } else {
      run.receipts = [...run.receipts, receipt].sort((a, b) => rankKey(a) - rankKey(b));
      run.headId = receipt.id;
      result.accepted = true;
      result.headChanged = !head || rankKey(receipt) > rankKey(head);
    }

    this.state.runs[runId] = run;
    this.persist();
    this.notify();

    if (!remote && this.channel) {
      this.channel.postMessage({ type: 'receipt', receipt, from: this.windowId });
    }
    return result;
  }

  ingestAll(receipts) {
    return receipts.map((r) => this.ingest(r));
  }

  reset() {
    this.state = { runs: {} };
    this.persist();
    this.notify();
  }
}
