// 虚拟时间调度器：不使用任何真实定时器，按脚本构造的时间线确定性地
// 派发“状态更新 / 可见性切换 / 显示帧”三类事件。显示帧只在可见区间
// 生成；同一时刻的事件顺序固定为 可见性 -> 状态更新 -> 显示帧，
// 与真实浏览器“帧回调前先消化完已排队任务”的语义一致。

export class VirtualScheduler {
  constructor() {
    this._time = 0;
    this._events = []; // { at, type, payload }
    this._seq = 0;
  }

  get now() {
    return this._time;
  }

  /** 绑定一个 now 函数，供 VisibleClock / 引擎使用 */
  createNowFn() {
    return () => this._time;
  }

  frame(at) {
    this._events.push({ at, type: 'frame', seq: this._seq++ });
    return this;
  }

  state(at, patch) {
    this._events.push({ at, type: 'state', payload: patch, seq: this._seq++ });
    return this;
  }

  visibility(at, visible) {
    this._events.push({ at, type: 'visibility', payload: visible, seq: this._seq++ });
    return this;
  }

  /**
   * @param {object} handlers { onState(patch), onVisibility(visible), onFrame() }
   * @returns {Array<{at:number,type:string}>} 实际派发记录
   */
  run(handlers) {
    const order = { visibility: 0, state: 1, frame: 2 };
    const queue = [...this._events].sort(
      (a, b) => a.at - b.at || order[a.type] - order[b.type] || a.seq - b.seq,
    );
    const log = [];
    for (const ev of queue) {
      this._time = ev.at;
      if (ev.type === 'state') handlers.onState(ev.payload);
      else if (ev.type === 'visibility') handlers.onVisibility(ev.payload);
      else handlers.onFrame();
      log.push({ at: ev.at, type: ev.type });
    }
    return log;
  }
}

/**
 * 在 [start,end] 内按固定间隔生成显示帧时间点（两端包含）。
 * 用于构造“显示区间”：每个时间点就是一个可见检查区间。
 */
export function frameGrid(start, end, interval) {
  const out = [];
  for (let t = start; t <= end; t += interval) out.push(t);
  if (out[out.length - 1] !== end) out.push(end);
  return out;
}
