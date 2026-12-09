// js/longtask-monitor.js
// 浏览器 PerformanceObserver('longtask') 封装：
// 记录主线程上持续 >=50ms 的任务（浏览器原生 Long Tasks 指标）。
// 测试与页面徽章都使用它作为“长任务数应为零”的权威度量。

export class LongTaskMonitor {
  constructor(global = globalThis) {
    this.global = global;
    this.entries = [];
    this.observer = null;
    this.running = false;
    const PO = global.PerformanceObserver;
    this.supported =
      typeof PO === 'function' &&
      typeof PO.prototype.observe === 'function' &&
      (!PO.supportedEntryTypes || PO.supportedEntryTypes.includes('longtask'));
    this._onEntries = (list) => {
      for (const entry of list.getEntries()) {
        this.entries.push({
          name: entry.name || 'longtask',
          startTime: entry.startTime,
          duration: entry.duration,
        });
      }
      if (this.onEntries) this.onEntries(this.entries.slice());
    };
  }

  start() {
    this.clear();
    if (!this.supported) return false;
    this.observer = new this.global.PerformanceObserver(this._onEntries);
    this.observer.observe({ entryTypes: ['longtask'] });
    this.running = true;
    return true;
  }

  clear() {
    this.entries.length = 0;
  }

  stop() {
    if (this.observer) {
      try { this.observer.disconnect(); } catch { /* noop */ }
    }
    this.observer = null;
    this.running = false;
  }

  /** 等待 longtask 条目回调送达（观察器回调在任务结束后的后续时机触发）。 */
  async settle(waitMs = 250) {
    await new Promise((resolve) => setTimeout(resolve, waitMs));
  }

  /** 轮询等待至少 quietMs 内没有新条目，最多 timeoutMs。 */
  async waitForQuiet({ timeoutMs = 2000, quietMs = 250 } = {}) {
    const deadline = Date.now() + timeoutMs;
    let lastCount = this.entries.length;
    let quietSince = Date.now();
    while (Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 50));
      if (this.entries.length !== lastCount) {
        lastCount = this.entries.length;
        quietSince = Date.now();
      } else if (Date.now() - quietSince >= quietMs) {
        return;
      }
    }
  }

  longTasksAtLeast(thresholdMs = 50) {
    return this.entries.filter((e) => e.duration >= thresholdMs - 1e-9);
  }

  get maxDurationMs() {
    return this.entries.reduce((m, e) => Math.max(m, e.duration), 0);
  }
}
