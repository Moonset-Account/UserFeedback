// 可见时间时钟：只在预览可见时累计时间。隐藏（暂停）期间时间冻结，
// 恢复后从冻结点继续，因此暂停跨过的关键时刻不会被错误跳过或平移。

export class VisibleClock {
  /**
   * @param {() => number} nowFn 时间源（真实 performance.now 或虚拟时钟）
   * @param {boolean} initialVisible 初始可见性
   */
  constructor(nowFn, initialVisible = true) {
    if (typeof nowFn !== 'function') {
      throw new Error('nowFn must be a function');
    }
    this._now = nowFn;
    this._visible = initialVisible;
    this._accum = 0; // 已确认的可见时长（毫秒）
    this._lastTick = nowFn();
  }

  get visible() {
    return this._visible;
  }

  /** 已累计的可见时间（毫秒），隐藏期间保持不变 */
  get visibleTime() {
    return this._accum;
  }

  setVisible(visible, now = this._now()) {
    if (visible === this._visible) return;
    if (this._visible) {
      // 可见 -> 隐藏：结算到隐藏时刻
      this._accum += Math.max(0, now - this._lastTick);
    }
    // 隐藏 -> 可见：新的计时窗口从此刻开始
    this._lastTick = now;
    this._visible = visible;
  }

  /**
   * 一个显示帧到达时结算时间。
   * 隐藏状态下不推进可见时间，只返回当前累计值。
   */
  tick(now = this._now()) {
    if (this._visible) {
      this._accum += Math.max(0, now - this._lastTick);
      this._lastTick = now;
    } else {
      // 隐藏期间被调用（例如真实 rAF 在后台仍偶尔触发）：对齐基准点，
      // 绝不把隐藏时长计入可见时间。
      this._lastTick = now;
    }
    return this._accum;
  }
}
