/**
 * 校签改版事件协议（纯 JS，无 DOM 依赖，可在浏览器与 Node 中加载）。
 *
 * 约定：
 *  1. 一枚“活签”是一个 Badge 对象；页面只向当前在用的活签发送改版事件。
 *  2. 同一枚签对同一个 eventId 只应答一次（精确一次）。
 *  3. 撤签（retire）立即摘除改版监听并标记 state = "retired"；
 *     即使旧对象被打印窗口等外部引用继续持有，监听器也不会再进入回调。
 *  4. 设备补送（deliverDelayed）可以指向任意对象（包括已撤签的旧对象），
 *     只有仍然存活且在册的签才会产生应答。
 */

export const REVISION_EVENT = 'revision';
export const ANSWER_EVENT = 'answer';

export class Badge extends EventTarget {
  #revisionHandler;

  constructor({ id, name, round = 1, onRevision = null } = {}) {
    super();
    this.id = String(id);
    this.name = String(name);
    this.round = round;
    this.state = 'live';
    /** 监听器是否仍挂在对象上（撤签后为 false）。 */
    this.listenerAttached = true;
    this.onRevision = typeof onRevision === 'function' ? onRevision : null;
    /** 已应答过的 eventId，用于“每个事件恰好一次”。 */
    this.answeredEventIds = new Set();
    /** 本签实际进入改版回调的应答记录。 */
    this.answerLog = [];
    /** 回调或应答分发中的异常（不向外抛出，避免中断整批投递）。 */
    this.errors = [];
    this.#revisionHandler = (event) => this.#receiveRevision(event);
    this.addEventListener(REVISION_EVENT, this.#revisionHandler);
  }

  get isLive() {
    return this.state === 'live';
  }

  #receiveRevision(event) {
    // 已撤签：监听器即使因外部引用被再次触发，也不能进入回调。
    if (this.state !== 'live') return;

    const detail = event && typeof event === 'object' ? event.detail : null;
    if (!detail || typeof detail.eventId !== 'string' || detail.eventId === '') {
      return; // 缺少事件标识的通知视为无效，不触发应答。
    }
    if (this.answeredEventIds.has(detail.eventId)) {
      return; // 同一事件重复投递，不再应答。
    }

    this.answeredEventIds.add(detail.eventId);
    const record = {
      badgeId: this.id,
      name: this.name,
      round: this.round,
      eventId: detail.eventId,
      note: typeof detail.note === 'string' ? detail.note : '',
      at: Date.now(),
    };
    this.answerLog.push(record);

    try {
      if (this.onRevision) this.onRevision(record, this);
    } catch (error) {
      this.errors.push({ phase: 'onRevision', eventId: record.eventId, message: String(error && error.message || error) });
    }
    try {
      this.dispatchEvent(new CustomEvent(ANSWER_EVENT, { detail: record }));
    } catch (error) {
      this.errors.push({ phase: 'answer-event', eventId: record.eventId, message: String(error && error.message || error) });
    }
  }

  /** 撤签：摘除监听、置为 retired。重复调用安全。 */
  retire() {
    if (this.state === 'retired') return false;
    this.state = 'retired';
    if (this.listenerAttached) {
      this.removeEventListener(REVISION_EVENT, this.#revisionHandler);
      this.listenerAttached = false;
    }
    return true;
  }
}

export class BadgeHub extends EventTarget {
  constructor({ onAnswer = null } = {}) {
    super();
    this.onAnswer = typeof onAnswer === 'function' ? onAnswer : null;
    this.round = 0;
    this.liveBadges = [];
    this.retiredBadges = [];
    /** 从当前活签收集到的应答。 */
    this.answers = [];
    this.revisionSeq = 0;
    /** 应答器抛错不会中断整批投递，错误在此留痕。 */
    this.deliveryErrors = [];
  }

  get liveCount() {
    return this.liveBadges.length;
  }

  get retiredCount() {
    return this.retiredBadges.length;
  }

  /**
   * 换入一批新签。调用方必须先 closeBatch()：
   * 同名新签 = 新对象、新 id、新轮次，名字可以完全相同。
   */
  installBatch(names, { round = null } = {}) {
    if (!Array.isArray(names)) throw new TypeError('names 必须是数组');
    if (this.liveBadges.length > 0) {
      throw new Error('换入新签前必须先关闭当前批次');
    }
    const roundNumber = Number.isInteger(round) ? round : this.round + 1;
    this.round = roundNumber;
    const badges = names.map((name, index) => {
      const badge = new Badge({
        id: `r${roundNumber}-b${String(index + 1).padStart(2, '0')}`,
        name,
        round: roundNumber,
      });
      // 内部记账挂在 answer 事件上，与用户可覆盖的 onRevision 钩子解耦。
      badge.addEventListener(ANSWER_EVENT, (event) => this.#handleAnswer(event.detail, badge));
      return badge;
    });
    this.liveBadges = badges;
    this.dispatchEvent(new CustomEvent('batch', { detail: { round: roundNumber, badges: badges.slice() } }));
    return badges.slice();
  }

  /** 关闭当前这一批：全部撤签并移出在用集合。重复调用安全。 */
  closeBatch() {
    const closed = this.liveBadges.slice();
    this.liveBadges = [];
    for (const badge of closed) {
      badge.retire();
      this.retiredBadges.push(badge);
    }
    if (closed.length > 0) {
      this.dispatchEvent(new CustomEvent('close', { detail: { badges: closed.slice() } }));
    }
    return closed;
  }

  #handleAnswer(record, badge) {
    // 应答只来自当前活签，且必须仍在册。
    if (!badge || badge.state !== 'live') return;
    if (!this.liveBadges.includes(badge)) return;

    this.answers.push(record);
    if (this.onAnswer) {
      try {
        this.onAnswer(record, badge);
      } catch (error) {
        this.deliveryErrors.push({ badgeId: badge.id, eventId: record.eventId, message: String(error && error.message || error) });
      }
    }
    try {
      this.dispatchEvent(new CustomEvent(ANSWER_EVENT, { detail: record }));
    } catch {
      /* 页面订阅者的异常不影响投递结果 */
    }
  }

  /**
   * 页面给每一枚正在使用的校签发一次改版事件。
   * 传入相同 eventId 视为同一事件的重复投递，不会产生第二次应答。
   */
  dispatchRevision({ eventId = null, note = '' } = {}) {
    const detail = {
      eventId: typeof eventId === 'string' && eventId !== '' ? eventId : `rev-${++this.revisionSeq}`,
      note: typeof note === 'string' ? note : '',
    };
    const targets = this.liveBadges.slice();
    const before = this.answers.length;
    let delivered = 0;
    let failed = 0;

    for (const badge of targets) {
      try {
        badge.dispatchEvent(new CustomEvent(REVISION_EVENT, { detail }));
        delivered += 1;
      } catch (error) {
        failed += 1;
        this.deliveryErrors.push({ badgeId: badge.id, eventId: detail.eventId, message: String(error && error.message || error) });
      }
    }

    return {
      detail,
      targeted: targets.length,
      delivered,
      failed,
      responded: this.answers.length - before,
    };
  }

  /**
   * 设备延迟补送：可以指向任何对象，包括已从页面摘除、但被打印窗口继续引用的旧签。
   * 旧签不会进入回调；仍在用的签若已应答过同一 eventId，也不会重复应答。
   */
  deliverDelayed(recipients, detail) {
    const list = Array.isArray(recipients) ? recipients : [];
    const before = this.answers.length;
    let delivered = 0;
    let failed = 0;

    for (const recipient of list) {
      if (!recipient || typeof recipient.dispatchEvent !== 'function') continue;
      try {
        recipient.dispatchEvent(new CustomEvent(REVISION_EVENT, { detail }));
        delivered += 1;
      } catch (error) {
        failed += 1;
        this.deliveryErrors.push({ recipient: String(recipient.id || 'unknown'), message: String(error && error.message || error) });
      }
    }

    return {
      targeted: list.length,
      delivered,
      failed,
      responded: this.answers.length - before,
    };
  }
}
