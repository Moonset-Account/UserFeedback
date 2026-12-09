/**
 * stability-monitor.js — 独立的 DOM 稳定性观测器。
 *
 * 产品页用它在界面上实时显示“卡片根节点被移出/替换次数”；
 * verify.html 的核验场景会另外安装一个完全独立的 MutationObserver 做交叉取证，
 * 不依赖本模块的自报数据。
 */

export class StabilityMonitor {
  /**
   * @param {HTMLElement} listEl 预览列表
   * @param {{roots: Map<string, HTMLElement>}} [renderer]
   */
  constructor(listEl, renderer = null) {
    this.listEl = listEl;
    this.renderer = renderer;
    /** @type {Array<{kind:string, cardId:string|null, uid:string|null, at:number}>} */
    this.events = [];
    this._observer = new MutationObserver((records) => this._record(records));
    this._observer.observe(listEl, { childList: true, subtree: false });
  }

  _record(records) {
    const now = performance.now();
    for (const record of records) {
      for (const node of record.removedNodes) {
        const root = node.nodeType === Node.ELEMENT_NODE && node.matches?.('[data-card-id]')
          ? node
          : null;
        if (root) {
          this.events.push({
            kind: 'card-root-removed',
            cardId: root.dataset.cardId ?? null,
            uid: root.dataset.instanceUid ?? null,
            at: now,
          });
        }
      }
      for (const node of record.addedNodes) {
        const root = node.nodeType === Node.ELEMENT_NODE && node.matches?.('[data-card-id]')
          ? node
          : null;
        if (root) {
          this.events.push({
            kind: 'card-root-added',
            cardId: root.dataset.cardId ?? null,
            uid: root.dataset.instanceUid ?? null,
            at: now,
          });
        }
      }
    }
  }

  /** 测量窗口内“卡片根节点被移出”的次数（替换/重插都会先产生 removed）。 */
  removalCount(since = 0) {
    return this.events.filter((e) => e.kind === 'card-root-removed' && e.at >= since).length;
  }

  reset() {
    this.events.length = 0;
  }

  snapshot() {
    return {
      events: this.events.map((e) => ({ ...e })),
      rootCount: this.renderer?.roots?.size ?? null,
      removalCount: this.removalCount(),
    };
  }

  stop() {
    this._observer.disconnect();
  }
}
