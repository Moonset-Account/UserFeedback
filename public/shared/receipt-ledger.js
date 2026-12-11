/**
 * 宿主页的回执账本：决定一份回执能不能被「应用」。
 *
 * 目标：
 * - 只认最终外框：回报的外框宽高必须等于宿主当前外框；
 * - 同一稳定外框最多应用一份：按外框纪元 + 尺寸签名去重；
 * - 旧模板/旧一帧的回执一律丢弃：自洽校验 + 单调序号；
 * - 高度单独变化会得到新的尺寸签名，因此仍会产生一份新回执；
 * - 应用回执只更新「已应用记录」，不会反过来修改外框尺寸，
 *   所以宿主页原样显示版别不会形成反馈回路。
 */

import { computeLayout, isConsistentReceipt } from './sizing.js';

export const REJECT_REASONS = Object.freeze({
  malformed: 'malformed',
  inconsistent: 'inconsistent',
  staleFrame: 'stale-frame',
  duplicate: 'duplicate',
  staleSeq: 'stale-seq',
});

const REASON_KEYS = ['malformed', 'inconsistent', 'stale-frame', 'duplicate', 'stale-seq'];

export class ReceiptLedger {
  constructor() {
    this.reset();
  }

  reset() {
    this.lastAppliedSeq = 0;
    this.appliedCount = 0;
    this.receivedCount = 0;
    this.rejectedCount = 0;
    this.reasons = Object.fromEntries(REASON_KEYS.map((k) => [k, 0]));
    this.lastApplied = null;
    this.appliedHistory = [];
    this.lastRejected = null;
    this.currentFrameKey = null;
    this.appliedForCurrentFrame = false;
    this.framesObserved = 0;
  }

  #reject(reason, receipt, at) {
    this.rejectedCount += 1;
    this.reasons[reason] = (this.reasons[reason] || 0) + 1;
    const entry = { status: 'rejected', reason, at, receipt };
    this.lastRejected = entry;
    return entry;
  }

  /**
   * @param {object} receipt 面板回执
   * @param {{w:number,h:number}} frame 宿主当前最终外框
   * @param {number} at 应用时刻（performance.now 或测试注入值）
   */
  receive(receipt, frame, at = 0) {
    this.receivedCount += 1;

    if (!receipt || typeof receipt !== 'object' || receipt.type !== 'panel-receipt') {
      return this.#reject(REJECT_REASONS.malformed, receipt, at);
    }
    if (!Number.isInteger(receipt.seq) || receipt.seq <= 0) {
      return this.#reject(REJECT_REASONS.malformed, receipt, at);
    }
    if (!isConsistentReceipt(receipt)) {
      return this.#reject(REJECT_REASONS.inconsistent, receipt, at);
    }
    if (!frame || receipt.outerW !== frame.w || receipt.outerH !== frame.h) {
      return this.#reject(REJECT_REASONS.staleFrame, receipt, at);
    }

    const frameKey = `${frame.w}x${frame.h}`;
    // 每次外框尺寸发生变化都是一段新的「稳定外框」；
    // A → B → A 回到旧尺寸时也重新开段，避免旧段的状态把新回执误判为重复。
    if (frameKey !== this.currentFrameKey) {
      this.currentFrameKey = frameKey;
      this.appliedForCurrentFrame = false;
      this.framesObserved += 1;
    }

    if (this.appliedForCurrentFrame) {
      return this.#reject(REJECT_REASONS.duplicate, receipt, at);
    }
    // 序号必须严格递增：哪怕外框回到旧尺寸，早先的迟到回执也不能被采纳。
    if (receipt.seq <= this.lastAppliedSeq) {
      return this.#reject(REJECT_REASONS.staleSeq, receipt, at);
    }

    this.lastAppliedSeq = receipt.seq;
    this.appliedForCurrentFrame = true;
    this.appliedCount += 1;

    const applied = {
      status: 'applied',
      reason: 'applied',
      at,
      receipt: { ...receipt },
      layout: computeLayout(receipt.outerW, receipt.outerH),
    };
    this.lastApplied = applied;
    this.appliedHistory.push(applied);
    if (this.appliedHistory.length > 60) this.appliedHistory.shift();
    return applied;
  }

  /** 当前外框是否已经应用过一份回执。 */
  isCurrentFrameSettled() {
    return this.appliedForCurrentFrame;
  }
}
