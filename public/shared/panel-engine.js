/**
 * 浮窗面板的选版与回执引擎。
 *
 * 面板在每个动画帧结束前「一次性」合并收到的全部外框尺寸，
 * 只按合并后最后一个外框（即最终外框）选版并计算内容尺寸。
 * 这样一帧内 192 → 216 的变化不会先后生成两份互相矛盾的版别。
 *
 * 回执序号 seq 在面板内单调递增；同一「稳定外框」只发一份，
 * 高度单独变化会形成新的尺寸签名，因此仍会发新的一份。
 *
 * 说明：本引擎纯粹是状态机，便于在 Node 中以合成输入做确定性测试；
 * 浏览器端的帧调度由 demo.js 负责（requestAnimationFrame）。
 */

import { computeLayout } from './sizing.js';

export class PanelEngine {
  constructor({ seqStart = 0 } = {}) {
    this.seq = seqStart;
    this.pending = null; // 本帧内最新收到的外框
    this.receivedFrames = 0;
    this.emittedCount = 0;
    this.pendingOutbox = [];
    this.lastFrame = null;
    this.lastEmittedSignature = null;
    this.lastEmittedLayout = null;
  }

  /** 宿主页推送外框尺寸；同帧内多次调用只保留最后一次。 */
  pushFrame(width, height) {
    this.receivedFrames += 1;
    this.pending = { w: width, h: height };
    return this.pending;
  }

  /** 本帧是否还有未处理的外框。 */
  hasPending() {
    return this.pending !== null;
  }

  /**
   * 帧末结算：按最终外框选版，生成至多一份回执。
   * 返回回执对象或 null（无待处理外框、或该稳定外框已发过）。
   */
  flushFrame(at = 0) {
    if (!this.pending) return null;
    const frame = this.pending;
    this.pending = null;
    this.lastFrame = { ...frame };

    const layout = computeLayout(frame.w, frame.h);
    const signature = layout.signature;

    // 稳定外框签名相同则视为同一份稳定外框，不重复发。
    if (this.lastEmittedSignature === signature) {
      this.lastEmittedLayout = layout;
      return null;
    }

    this.seq += 1;
    this.emittedCount += 1;
    this.lastEmittedSignature = signature;
    this.lastEmittedLayout = layout;

    const receipt = Object.freeze({
      type: 'panel-receipt',
      seq: this.seq,
      outerW: layout.outerW,
      outerH: layout.outerH,
      tier: layout.tier,
      padding: layout.padding,
      contentW: layout.contentW,
      contentH: layout.contentH,
      emittedAt: at,
    });

    this.pendingOutbox.push(receipt);
    return receipt;
  }

  /** 取出所有已生成、尚未交付的回执（交付顺序由传输层决定）。 */
  drainOutbox() {
    const out = this.pendingOutbox;
    this.pendingOutbox = [];
    return out;
  }

  /** 供演示「迟到回执」：把一个旧外框回执按当前序号重新打包。 */
  makeStaleReceipt(outerW, outerH, { seq = this.seq + 1 } = {}) {
    const layout = computeLayout(outerW, outerH);
    if (seq > this.seq) this.seq = seq;
    return {
      type: 'panel-receipt',
      seq,
      outerW: layout.outerW,
      outerH: layout.outerH,
      tier: layout.tier,
      padding: layout.padding,
      contentW: layout.contentW,
      contentH: layout.contentH,
      emittedAt: 0,
    };
  }
}
