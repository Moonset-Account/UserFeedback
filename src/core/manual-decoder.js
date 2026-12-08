// ManualDecoder —— 确定性测试用解码器。
// decode(index) 只登记一个 deferred，由测试在任意时刻、按任意顺序 complete()，
// 从而精确复现“迟到的帧晚于后一次定位才解码完成”以及“颠倒完成顺序”。
// complete() 时才通过 registry.track() 产出已完成位图，
// 与真实解码器“解码完成那一刻位图才存在”的时序一致。

export class ManualDecoder {
  /**
   * @param {object} opts
   * @param {Array<{index:number,color?:string,label?:string}>} [opts.frames]
   * @param {import('./bitmap-registry.js').BitmapRegistry} [opts.registry]
   * @param {(frame:object)=>any} [opts.bitmapFactory]  生成位图替身
   */
  constructor(opts = {}) {
    this.frames = opts.frames || [];
    this.frameCount = opts.frameCount ?? this.frames.length;
    this.registry = opts.registry || null;
    this.bitmapFactory = opts.bitmapFactory || null;
    /** @type {Map<number, {resolve:Function,reject:Function}>} */
    this.pending = new Map();
    this.decodeCalls = [];
    this.completionOrder = [];
    this.failureOrder = [];
  }

  decode(index) {
    this.decodeCalls.push(index);
    let resolve;
    let reject;
    const promise = new Promise((res, rej) => {
      resolve = res;
      reject = rej;
    });
    this.pending.set(index, { resolve, reject, promise });
    return promise;
  }

  /** 按指定帧完成解码；bitmap 可显式传入（通常是位图替身）。 */
  complete(index, bitmap) {
    const job = this.pending.get(index);
    if (!job) throw new Error(`ManualDecoder: 帧 ${index} 没有在途解码`);
    this.pending.delete(index);
    this.completionOrder.push(index);

    let produced = bitmap;
    if (produced === undefined || produced === null) {
      const frame = this.frames[index] || { index };
      if (!this.bitmapFactory) {
        throw new Error('ManualDecoder.complete 需要 bitmap 或 bitmapFactory');
      }
      produced = this.bitmapFactory(frame);
    }

    const entry = this.registry
      ? this.registry.track(produced, { index, tag: 'manual-frame' })
      : { id: null, bitmap: produced, index, closed: false };
    job.resolve(entry);
    return entry;
  }

  fail(index, error) {
    const job = this.pending.get(index);
    if (!job) throw new Error(`ManualDecoder: 帧 ${index} 没有在途解码`);
    this.pending.delete(index);
    this.failureOrder.push(index);
    job.reject(error || new Error(`manual decode failure at frame ${index}`));
  }

  get pendingCount() {
    return this.pending.size;
  }
}

/** 让出若干个微任务，使 async/await 链上的反应（提交/关闭）执行完毕。 */
export async function nextTicks(count = 3) {
  for (let i = 0; i < count; i += 1) {
    await Promise.resolve();
  }
}
