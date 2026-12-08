// BitmapRegistry：所有“已完成位图”的唯一生命周期账本。
//
// 约定：
//  - 解码器每产出一张已解码位图（真实 ImageBitmap 或测试替身），立即 track()；
//  - 阅读器决定提交 / 淘汰 / 丢弃时，必须通过 close(entry, reason) 释放；
//  - close 会调用位图自身的 close()（ImageBitmap.close() 释放解码位图内存）；
//  - liveCount 表示“已完成且尚未释放”的位图数，peakLive 记录过程中的峰值。
//
// 题面的核心内存约束：连续跨越 32 帧、以及 45 帧逆序完成时，
// peakLive 与结束时 liveCount 都必须 <= 2（当前帧 1 张 + 至多 1 张预取）。

export class BitmapRegistry {
  constructor(options = {}) {
    this.label = options.label || 'bitmap-registry';
    this._entries = new Map();
    this._listeners = new Set();
    this._nextId = 1;

    this.liveCount = 0;
    this.peakLive = 0;
    this.createdCount = 0;
    this.closedCount = 0;
    this.staleClosedCount = 0;
    this.evictedClosedCount = 0;
    this.disposedClosedCount = 0;
  }

  onEvent(listener) {
    this._listeners.add(listener);
    return () => this._listeners.delete(listener);
  }

  _emit(event) {
    for (const listener of this._listeners) {
      try {
        listener(event);
      } catch {
        // 统计监听器异常不得影响阅读器主流程
      }
    }
  }

  track(bitmap, meta = {}) {
    const id = this._nextId++;
    const entry = {
      id,
      bitmap,
      index: meta.index === undefined ? null : meta.index,
      tag: meta.tag || 'frame',
      closed: false,
      reason: null,
      trackedAt: Date.now(),
    };
    this._entries.set(id, entry);
    this.liveCount += 1;
    this.createdCount += 1;
    if (this.liveCount > this.peakLive) this.peakLive = this.liveCount;
    this._emit({
      type: 'track',
      id,
      index: entry.index,
      tag: entry.tag,
      liveCount: this.liveCount,
      peakLive: this.peakLive,
    });
    return entry;
  }

  close(entry, reason = 'release') {
    if (!entry || entry.closed) return false;
    entry.closed = true;
    entry.reason = reason;
    this._entries.delete(entry.id);
    this.liveCount -= 1;
    this.closedCount += 1;
    if (reason === 'stale-late-completion' || reason === 'stale-prefetch') {
      this.staleClosedCount += 1;
    } else if (reason.startsWith('evict') || reason === 'replace-prefetch') {
      this.evictedClosedCount += 1;
    } else if (reason === 'dispose') {
      this.disposedClosedCount += 1;
    }

    let closeError = null;
    try {
      if (entry.bitmap && typeof entry.bitmap.close === 'function') {
        entry.bitmap.close();
      }
    } catch (err) {
      closeError = err;
    }

    this._emit({
      type: 'close',
      id: entry.id,
      index: entry.index,
      reason,
      closeError: closeError && closeError.message,
      liveCount: this.liveCount,
      peakLive: this.peakLive,
    });
    return true;
  }

  get(entryId) {
    return this._entries.get(entryId) || null;
  }

  heldEntries() {
    return Array.from(this._entries.values()).map((e) => ({
      id: e.id,
      index: e.index,
      tag: e.tag,
      reason: e.reason,
    }));
  }

  snapshot() {
    return {
      label: this.label,
      liveCount: this.liveCount,
      peakLive: this.peakLive,
      createdCount: this.createdCount,
      closedCount: this.closedCount,
      staleClosedCount: this.staleClosedCount,
      evictedClosedCount: this.evictedClosedCount,
      disposedClosedCount: this.disposedClosedCount,
      held: this.heldEntries(),
    };
  }
}
