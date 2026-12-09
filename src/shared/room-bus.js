/**
 * 同源两份文档之间的消息总线（BroadcastChannel，localhost 同源）。
 *
 * - RoomSync：同步“房间主题意图”与联动开关。展签节点本身始终由真实 DOM
 *   跨文档移动（appendChild 自动 adopt），不靠消息复制节点。
 * - BudgetReporter：互相汇报 CSSStyleSheet 构造计数，驱动页面 HUD 合计。
 */

export const ROOM_CHANNEL = 'exhibit-room-v2';
export const BUDGET_CHANNEL = 'exhibit-budget-v1';

export function createChannel(name) {
  if (typeof BroadcastChannel === 'undefined') return null;
  try {
    return new BroadcastChannel(name);
  } catch {
    return null;
  }
}

/**
 * 房间主题 / 联动同步。
 * 消息协议：
 *   { kind:'room', type:'theme', source:'main'|'cast', theme, linked }
 *   { kind:'room', type:'link',  source, linked, theme }
 * linked=false 的 theme 消息只是“对端文档本地主题”的状态汇报，
 * 接收方不应据此改变自己的颜色（用于验证两份文档可处于不同主题且不串色）。
 */
export class RoomSync {
  constructor(role, handlers = {}) {
    this.role = role;
    this.linked = true;
    this.theme = 'red';
    this.handlers = handlers;
    this.channel = createChannel(ROOM_CHANNEL);
    this._handler = (event) => {
      const msg = event.data;
      if (!msg || msg.kind !== 'room' || msg.source === this.role) return;
      if (msg.type === 'theme') this.handlers.onRemoteTheme?.(msg);
      else if (msg.type === 'link') this.handlers.onRemoteLink?.(msg);
    };
    this.channel?.addEventListener('message', this._handler);
  }

  sendTheme(theme, linked = this.linked) {
    this.theme = theme;
    this.channel?.postMessage({ kind: 'room', type: 'theme', source: this.role, theme, linked, at: Date.now() });
  }

  sendLink(linked, theme = this.theme) {
    this.linked = Boolean(linked);
    this.channel?.postMessage({ kind: 'room', type: 'link', source: this.role, linked: this.linked, theme, at: Date.now() });
  }

  destroy() {
    this.channel?.removeEventListener('message', this._handler);
    this.channel?.close();
    this.channel = null;
  }
}

/** 预算报告：两个文档互相汇报自己的构造计数。 */
export class BudgetReporter {
  constructor(role) {
    this.role = role;
    this.channel = createChannel(BUDGET_CHANNEL);
    this.reports = new Map();
    this.onReport = null;
    this._handler = (event) => {
      const msg = event.data;
      if (!msg || msg.kind !== 'budget-report' || !msg.report) return;
      this.reports.set(msg.report.scope, msg.report);
      this.onReport?.(msg.report);
    };
    this._requestHandler = (event) => {
      const msg = event.data;
      if (msg?.kind === 'budget-request') this.onRequest?.();
    };
    this.channel?.addEventListener('message', this._handler);
    this.channel?.addEventListener('message', this._requestHandler);
  }

  report(snapshot) {
    this.reports.set(snapshot.scope, snapshot);
    this.channel?.postMessage({ kind: 'budget-report', report: snapshot, at: Date.now() });
  }

  requestAll() {
    this.channel?.postMessage({ kind: 'budget-request', from: this.role, at: Date.now() });
  }

  /** 已知对端报告时求合计；未知则只算本端。 */
  totalWith(ownScope, ownCount) {
    let total = ownCount;
    for (const [scope, report] of this.reports) {
      if (scope !== ownScope) total += report.count;
    }
    return total;
  }

  destroy() {
    this.channel?.removeEventListener('message', this._handler);
    this.channel?.removeEventListener('message', this._requestHandler);
    this.channel?.close();
    this.channel = null;
  }
}
