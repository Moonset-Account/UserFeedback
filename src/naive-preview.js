// 对照实现（故意保留题面描述的缺陷，仅用于证明测试套件能区分对错）：
// - 每个状态更新都立即直接绘制到可见画布，不做同帧合并；
// - 用墙钟时间驱动动画，暂停期间时间继续流逝，恢复后位置跳变；
// - 隐藏期间也照常绘制。
// 它与正确实现暴露相同的 pushState/setVisible/handleFrame 接口。

import { samplePose } from './keyframes.js';
import { renderFrame } from './render.js';

export class NaivePreview {
  constructor({ target, keyframes, now, initialVisible = true, initialState }) {
    this.target = target;
    this.width = target.width;
    this.height = target.height;
    this.keyframes = keyframes;
    this._now = now;
    this._visible = initialVisible;
    this._state = { ...initialState };
    this._start = now();
    this.stats = {
      commits: 0,
      updatesReceived: 0,
      updatesCoalesced: 0,
      framesWhileHidden: 0,
      framesSkippedClean: 0,
      commitLog: [],
    };
  }

  get visible() {
    return this._visible;
  }

  get visibleTime() {
    // 缺陷：返回未扣除暂停时长的墙钟时间
    return this._now() - this._start;
  }

  setVisible(visible) {
    this._visible = visible;
  }

  _drawDirect(reason) {
    const wallTime = this._now() - this._start;
    const pose = samplePose(this.keyframes, wallTime);
    const ctx = this.target.getContext('2d');
    const drawn = renderFrame(ctx, this.width, this.height, pose, this._state);
    this.stats.commits++;
    this.stats.commitLog.push({
      atMs: this._now(),
      visibleTime: wallTime,
      x: drawn.x,
      y: drawn.y,
      color: drawn.color,
      size: drawn.size,
      reason,
    });
  }

  pushState(patch) {
    this.stats.updatesReceived++;
    this._state = { ...this._state, ...patch };
    // 缺陷：更新即绘制，同一帧内 N 个更新 => N 次绘制
    this._drawDirect('state-update');
  }

  handleFrame() {
    if (!this._visible) this.stats.framesWhileHidden++;
    // 缺陷：每个显示帧无条件再画一次
    this._drawDirect('frame');
    const wallTime = this._now() - this._start;
    return {
      committed: true,
      visibleTime: wallTime,
      pose: samplePose(this.keyframes, wallTime),
      state: { ...this._state },
    };
  }
}
