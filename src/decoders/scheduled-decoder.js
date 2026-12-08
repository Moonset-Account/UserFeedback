// ScheduledFrameDecoder —— 对真实 createImageBitmap 解码的可编排包装。
//
// 两种完成策略：
//  - { kind:'timed', seed, minDelay, maxDelay }：每次 decode 用确定性种子
//    生成延迟后再做真实解码，模拟“异步帧可晚于后一次定位才完成”的自然时序；
//  - { kind:'manual-queue' }：decode 只入队，由场景 / 测试调用 drainQueue(order)
//    按 'fifo' | 'reverse' | 显式下标数组 顺序逐个执行真实解码，
//    用于精确复现“45 帧颠倒完成顺序（44→0）”。
//
// 关键：位图只在任务真正执行 _produce() 时才创建并 track，
// 队列中等待的任务不持有任何已完成位图。

export function mulberry32(seed) {
  let a = seed >>> 0;
  return function random() {
    a += 0x6d2b79f5;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function seededDelay(index, seed, minDelay, maxDelay) {
  const rnd = mulberry32((seed >>> 0) + index * 7919 + 104729);
  return Math.round(minDelay + rnd() * Math.max(0, maxDelay - minDelay));
}

export class ScheduledFrameDecoder {
  constructor(options) {
    if (!options || !Array.isArray(options.frames)) {
      throw new Error('ScheduledFrameDecoder 需要 frames 数组');
    }
    this.frames = options.frames;
    this.registry = options.registry || null;
    this.policy = options.policy || { kind: 'timed', seed: 49568, minDelay: 20, maxDelay: 120 };
    this.decodeBitmap =
      options.decodeBitmap || ((frame) => globalThis.createImageBitmap(frame.blob));

    this.frameCount = this.frames.length;
    this.requestOrder = [];
    this.completionOrder = [];
    this.queue = [];
    this._drainRunning = false;
    this._timers = new Set();
  }

  decode(index) {
    this.requestOrder.push(index);
    if (this.policy.kind === 'timed') {
      return this._decodeTimed(index);
    }
    // manual-queue：登记任务，不立即解码。
    return new Promise((resolve, reject) => {
      this.queue.push({ index, resolve, reject });
    });
  }

  _decodeTimed(index) {
    const policy = this.policy;
    const delay = seededDelay(
      index,
      policy.seed ?? 1,
      policy.minDelay ?? 20,
      policy.maxDelay ?? 120
    );
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this._timers.delete(timer);
        this._produce(index).then(resolve, reject);
      }, delay);
      this._timers.add(timer);
    });
  }

  async _produce(index) {
    const frame = this.frames[index];
    if (!frame) throw new Error(`ScheduledFrameDecoder: 未知帧下标 ${index}`);
    const bitmap = await this.decodeBitmap(frame);
    if (this.registry) {
      const entry = this.registry.track(bitmap, { index, tag: 'synthetic-frame' });
      this.completionOrder.push(index);
      return entry;
    }
    this.completionOrder.push(index);
    return { id: null, bitmap, index, closed: false };
  }

  /**
   * 排空手动队列。order:
   *  - 'fifo'：按入队顺序（0,1,2,...）
   *  - 'reverse'：按入队逆序（最后入队的先完成）
   *  - number[]：显式完成顺序（会复制，不修改入参数组）
   * @returns {Promise<number[]>} 实际完成的帧下标顺序
   */
  async drainQueue(order = 'fifo') {
    if (this._drainRunning) throw new Error('drainQueue 已在执行中');
    this._drainRunning = true;
    const explicit = Array.isArray(order) ? order.slice() : null;
    const producedOrder = [];
    try {
      while (this.queue.length > 0) {
        let job;
        if (explicit) {
          const wanted = explicit.shift();
          const pos = this.queue.findIndex((item) => item.index === wanted);
          if (pos === -1) {
            throw new Error(`drainQueue: 完成顺序中的帧 ${wanted} 不在队列里`);
          }
          job = this.queue.splice(pos, 1)[0];
        } else if (order === 'reverse') {
          job = this.queue.pop();
        } else {
          job = this.queue.shift();
        }

        const entry = await this._produce(job.index);
        producedOrder.push(job.index);
        job.resolve(entry);
        // 给阅读器的 await 反应（代次判定 / 提交 / 关闭）两个微任务槽，
        // 保证下一张位图创建前上一张的归属已决。
        await Promise.resolve();
        await Promise.resolve();
      }
    } finally {
      this._drainRunning = false;
    }
    return producedOrder;
  }

  async cancelTimers() {
    for (const timer of this._timers) clearTimeout(timer);
    this._timers.clear();
  }
}
