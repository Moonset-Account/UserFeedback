/**
 * store.js — 分享组件工作台的本地状态容器（零依赖、无网络）。
 *
 * 设计要点（对应题面的稳定性要求）：
 *  - cards 数组按稳定 id 持有卡片，所有更新都是“原地修改目标卡片字段 + 通知”，
 *    渲染层据此只做定向 DOM 更新，绝不按索引重建列表；
 *  - toggleTitle 只切换目标卡片的标题分发状态，不触碰其它卡片；
 *  - setCount 只在尾部追加/裁剪，已有卡片 id 与顺序保持不变；
 *  - swapSlotOrder 只改变全局插槽画面顺序。
 */

import {
  CANONICAL_SLOT_ORDERS,
  makeSyntheticCards,
  normalizeSlotOrder,
  renderPublicJSON,
  renderPublicText,
  swapSlotOrder as swapOrder,
} from './share-model.js';

export class ShareStore {
  /**
   * @param {{count?: number, slotOrder?: string[], targetId?: string}} [options]
   */
  constructor(options = {}) {
    const count = Number.isFinite(options.count) ? options.count : 32;
    this.cards = makeSyntheticCards(count);
    this.slotOrder = normalizeSlotOrder(options.slotOrder ?? CANONICAL_SLOT_ORDERS.NAMED_FIRST);
    this.targetId = options.targetId ?? this.cards[0]?.id ?? 'share-card-01';
    /** 目标卡片累计“加上标题”的次数，用于给每次分发一个可区分的合成标题。 */
    this.addSequence = 0;
    /** 目标卡片标题切换操作累计次数（每次 click 计一次，无论加/移）。 */
    this.titleToggleCount = 0;
    this._listeners = new Set();
    this.version = 0;
  }

  subscribe(listener) {
    this._listeners.add(listener);
    return () => this._listeners.delete(listener);
  }

  _emit(reason) {
    this.version += 1;
    for (const listener of this._listeners) {
      try {
        listener({ reason, version: this.version, store: this });
      } catch (err) {
        // 单个监听者出错不应破坏状态与其它监听者。
        console.error('[ShareStore] listener error', err);
      }
    }
  }

  getCard(id) {
    return this.cards.find((card) => card.id === id) ?? null;
  }

  get targetCard() {
    return this.getCard(this.targetId);
  }

  /**
   * 切换指定卡片（默认是题面指定的第一张 share-card-01）的标题分发状态。
   * 加标题时写入一次新的“分发标题”（带分发序号，便于证明导出没有旧缓存）；
   * 移去标题时把 title 置为 null，投影层自动回退后备文案。
   * @returns {{card: object, action: 'add'|'remove', step: number}}
   */
  toggleTitle(id = this.targetId) {
    const card = this.getCard(id);
    if (!card) throw new Error(`ShareStore.toggleTitle: unknown card id ${id}`);
    let action;
    if (card.title == null) {
      this.addSequence += 1;
      card.title = `分发标题 · ${card.id} · 第 ${this.addSequence} 次分发`;
      action = 'add';
    } else {
      card.title = null;
      action = 'remove';
    }
    this.titleToggleCount += 1;
    this._emit(`toggle-title:${id}:${action}`);
    return { card, action, step: this.titleToggleCount };
  }

  /**
   * 设置组件数量。增加时在尾部用同一套合成规则追加新卡片（id 接续编号）；
   * 减少时裁剪尾部。已有卡片的对象引用与顺序不变。
   */
  setCount(count) {
    const next = Math.max(0, Math.floor(Number(count)));
    if (!Number.isFinite(next)) throw new Error(`ShareStore.setCount: invalid count ${count}`);
    if (next === this.cards.length) {
      this._emit('set-count:unchanged');
      return { count: next, added: 0, removed: 0 };
    }
    let added = 0;
    let removed = 0;
    if (next > this.cards.length) {
      // 重新生成完整序列后只取尾部新增段：编号天然接续（share-card-33 …），
      // 而 this.cards 中已有卡片的对象引用与顺序完全不变。
      const oldLength = this.cards.length;
      const extra = makeSyntheticCards(next).slice(oldLength);
      this.cards = this.cards.concat(extra);
      added = extra.length;
    } else {
      removed = this.cards.length - next;
      this.cards = this.cards.slice(0, next);
    }
    if (!this.getCard(this.targetId)) {
      this.targetId = this.cards[0]?.id ?? 'share-card-01';
    }
    this._emit(`set-count:${next}`);
    return { count: next, added, removed };
  }

  /** 交换两种插槽的画面显示顺序。 */
  swapSlotOrder() {
    this.slotOrder = swapOrder(this.slotOrder);
    this._emit(`swap-slot-order:${this.slotOrder.join('+')}`);
    return [...this.slotOrder];
  }

  /** 恢复题面初始场景：32 个组件、具名→无名、目标卡片标题回到初始省略态。 */
  resetScenario() {
    this.cards = makeSyntheticCards(32);
    this.slotOrder = [...CANONICAL_SLOT_ORDERS.NAMED_FIRST];
    this.targetId = 'share-card-01';
    this.addSequence = 0;
    this.titleToggleCount = 0;
    this._emit('reset-scenario');
    return true;
  }

  exportText() {
    return renderPublicText(this.cards, this.slotOrder);
  }

  exportJSON() {
    return renderPublicJSON(this.cards, this.slotOrder);
  }
}
