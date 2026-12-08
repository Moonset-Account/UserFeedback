// 离屏预览引擎（被测的正确实现）。
//
// 题面约束：
// 1. 动画进度按“实际可见时间”累计，隐藏/暂停期间不计时；
// 2. 同一显示帧之前到达的任意多个状态更新，只合并并呈现最后一个；
// 3. 每个可见检查区间（一个显示帧）最多向可见画布提交一次绘制；
//    没有新状态、也不在恢复后首帧时，跳过提交（0 次）；
// 4. 隐藏期间永远不提交；恢复后首帧即使没有新状态也必须提交，
//    且停在按可见时间计算出的正确位置。

import { VisibleClock } from './visible-clock.js';
import { samplePose } from './keyframes.js';
import {
  createOffscreenCanvas,
  renderFrame,
} from './render.js';

export const DEFAULT_STATE = Object.freeze({
  color: '#4cc9f0',
  size: 24,
});

export class OffscreenPreview {
  /**
   * @param {object} opts
   * @param {HTMLCanvasElement} opts.target 可见画布
   * @param {Array<{t:number,x:number,y:number}>} opts.keyframes 升序关键帧
   * @param {() => number} opts.now 时间源（真实或虚拟）
   * @param {boolean} [opts.initialVisible]
   * @param {object} [opts.initialState]
   */
  constructor({
    target,
    keyframes,
    now,
    initialVisible = true,
    initialState = DEFAULT_STATE,
  }) {
    if (!target || typeof target.getContext !== 'function') {
      throw new Error('target canvas is required');
    }
    this.target = target;
    this.width = target.width;
    this.height = target.height;
    this.keyframes = keyframes;
    this.clock = new VisibleClock(now, initialVisible);
    this._now = now;

    // 离屏缓冲：所有绘制先发生在这里
    this.offscreen = createOffscreenCanvas(this.width, this.height);
    this.offCtx = this.offscreen.getContext('2d');
    this.visibleCtx = this.target.getContext('2d');

    // 待呈现状态队列：同一显示帧内只保留最后一个
    this._pendingState = { ...initialState };
    this._stateDirty = false;
    // 恢复可见后的第一帧必须重绘
    this._visibilityDirty = initialVisible;

    // 遥测：提交次数、合并的更新数、每次提交对应的可见时间/状态
    this.stats = {
      commits: 0,
      updatesReceived: 0,
      updatesCoalesced: 0,
      framesWhileHidden: 0,
      framesSkippedClean: 0,
      commitLog: [],
    };

    this._lastPose = null;
  }

  get visible() {
    return this.clock.visible;
  }

  get visibleTime() {
    return this.clock.visibleTime;
  }

  setVisible(visible) {
    const wasVisible = this.clock.visible;
    this.clock.setVisible(visible, this._now());
    if (!wasVisible && visible) {
      // 恢复后首帧强制提交
      this._visibilityDirty = true;
    }
  }

  /**
   * 接收一个状态更新。同一显示帧内可到达数十个：这里直接覆盖待呈现
   * 状态，旧值被合并丢弃，只留最后一个。
   */
  pushState(patch) {
    this.stats.updatesReceived++;
    if (this._stateDirty) this.stats.updatesCoalesced++;
    this._pendingState = { ...this._pendingState, ...patch };
    this._stateDirty = true;
  }

  /**
   * 显示帧入口（由真实 rAF 或虚拟调度器驱动）。
   * @returns {{committed:boolean, visibleTime:number, pose:object, state:object}}
   */
  handleFrame() {
    const now = this._now();
    const visibleTime = this.clock.tick(now);
    const pose = samplePose(this.keyframes, visibleTime);
    this._lastPose = pose;

    if (!this.clock.visible) {
      // 暂停/隐藏：不计时推进、不提交。待呈现状态保留，恢复后仍可合并。
      this.stats.framesWhileHidden++;
      return { committed: false, visibleTime, pose, state: this._pendingState };
    }

    const mustDraw = this._stateDirty || this._visibilityDirty;
    if (!mustDraw) {
      this.stats.framesSkippedClean++;
      return { committed: false, visibleTime, pose, state: this._pendingState };
    }

    // 取本帧最终状态：本帧之前到达的所有更新只剩这一个值
    const state = { ...this._pendingState };
    const drawn = renderFrame(
      this.offCtx,
      this.width,
      this.height,
      pose,
      state,
    );

    // 唯一的可见提交：离屏 -> 可见画布，一次 drawImage
    this.visibleCtx.clearRect(0, 0, this.width, this.height);
    this.visibleCtx.drawImage(this.offscreen, 0, 0);

    this.stats.commits++;
    this.stats.commitLog.push({
      atMs: now,
      visibleTime,
      x: drawn.x,
      y: drawn.y,
      color: drawn.color,
      size: drawn.size,
      fromVisibility: this._visibilityDirty,
      fromState: this._stateDirty,
    });

    this._stateDirty = false;
    this._visibilityDirty = false;
    return { committed: true, visibleTime, pose, state };
  }
}
