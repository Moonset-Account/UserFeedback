// FrameReader —— 异步帧阅读器的正确实现（与 DOM / 具体解码方式解耦）。
//
// 解决题面中的两个问题：
//  1) 竞态：异步解码可能晚于用户的后一次定位才完成。
//     每次 goto() 都递增单调的导航代次 navSeq；解码完成回调只有在
//     “代次仍是最新”且“目标帧仍是当前目标”时才允许上画布，
//     否则该位图立即 close() 释放，绝不覆盖最后一次定位的画面。
//  2) 内存：已完成位图只保留 current（画布正在显示）+ 至多一张 prefetch（相邻帧），
//     上限 2。切换 / 淘汰 / 过期 / dispose 时都通过 BitmapRegistry 释放，
//     不存在只进不出的位图缓存。
//
// 解码器契约：decoder.decode(index) -> Promise<RegistryEntry>
//   RegistryEntry 由 BitmapRegistry.track() 产生，形如 { id, bitmap, index, closed }。

import { BitmapRegistry } from './bitmap-registry.js';

export const MAX_HELD_COMPLETED_BITMAPS = 2;

export class FrameReader {
  /**
   * @param {object} opts
   * @param {HTMLCanvasElement|{width:number,height:number,getContext:()=>any}} opts.canvas
   * @param {object} opts.decoder  具备 decode(index) 的异步解码器
   * @param {BitmapRegistry} [opts.registry]
   * @param {number} [opts.frameCount]  帧总数（用于钳制与预取边界）
   * @param {number} [opts.maxKept]      保留已完成位图上限，默认 2
   * @param {(event:object)=>void} [opts.onEvent]
   */
  constructor(opts) {
    if (!opts || !opts.canvas) throw new Error('FrameReader 需要 canvas');
    if (!opts.decoder || typeof opts.decoder.decode !== 'function') {
      throw new Error('FrameReader 需要 decoder.decode(index)');
    }
    this.canvas = opts.canvas;
    this.ctx = opts.ctx || this.canvas.getContext('2d');
    this.decoder = opts.decoder;
    this.registry = opts.registry || new BitmapRegistry({ label: 'frame-reader' });
    this.frameCount =
      opts.frameCount === undefined || opts.frameCount === null
        ? (this.decoder.frameCount ?? null)
        : opts.frameCount;
    this.maxKept = opts.maxKept ?? MAX_HELD_COMPLETED_BITMAPS;
    this.onEvent = typeof opts.onEvent === 'function' ? opts.onEvent : () => {};

    // current / prefetch 均为 { index, entry }
    this.current = null;
    this.prefetch = null;

    this.targetIndex = null;
    this.navSeq = 0;
    this.disposed = false;

    this.activeDecodes = new Set();

    this.stats = {
      navigations: 0,
      commits: 0,
      currentRepaints: 0,
      prefetchPromoted: 0,
      prefetchesStarted: 0,
      prefetchAdopted: 0,
      prefetchEvicted: 0,
      staleDiscarded: 0,
      decodeErrors: 0,
      disposed: 0,
    };
  }

  clampIndex(rawIndex) {
    let i = typeof rawIndex === 'number' ? rawIndex : Number(rawIndex);
    if (!Number.isFinite(i)) i = 0;
    i = Math.trunc(i);
    if (this.frameCount !== null && this.frameCount !== undefined) {
      if (i < 0) return 0;
      if (i > this.frameCount - 1) return this.frameCount - 1;
    }
    return i;
  }

  _emit(type, data = {}) {
    const event = {
      type,
      at: Date.now(),
      reader: 'FrameReader',
      ...data,
      state: this.getState(),
    };
    try {
      this.onEvent(event);
    } catch {
      // 外部回调异常不影响阅读器状态机
    }
  }

  /**
   * 定位到第 rawIndex 帧（内部下标，0-based）。
   * 连续快速调用时，只有最后一次定位的解码结果可以上画布。
   * @returns {Promise<{index:number, seq:number, committed:boolean, stale?:boolean, source?:string, error?:any}>}
   */
  async goto(rawIndex) {
    if (this.disposed) {
      return { index: this.clampIndex(rawIndex), seq: this.navSeq, committed: false, disposed: true };
    }
    const index = this.clampIndex(rawIndex);
    const seq = ++this.navSeq;
    this.targetIndex = index;
    this.stats.navigations += 1;
    this._emit('navigation', { index, seq });

    // 快路径 1：当前画布已经是该帧，只需重绘（不重复解码、不增加持有）。
    if (this.current && this.current.index === index && !this.current.entry.closed) {
      this._paint(this.current.entry.bitmap);
      this.stats.currentRepaints += 1;
      this._emit('repaint-current', { index, seq });
      return this._result(index, seq, true, 'current');
    }

    // 快路径 2：预取位图正好是目标帧 -> 同步提升，旧当前帧随即释放。
    if (this.prefetch && this.prefetch.index === index && !this.prefetch.entry.closed) {
      const held = this.prefetch;
      this.prefetch = null;
      this.stats.prefetchPromoted += 1;
      this._commit(held, seq, 'prefetch');
      this._schedulePrefetch(index);
      return this._result(index, seq, true, 'prefetch');
    }

    // 路径 3：需要解码。先释放与目标不同的预取，保证新位图完成的瞬间
    // 账本上最多是“旧当前帧 + 新位图”= 2，而不是 3。
    this._clearPrefetch('evict-prefetch-before-navigation');

    const decodePromise = this.decoder.decode(index);
    this.activeDecodes.add(decodePromise);

    let entry;
    try {
      entry = await decodePromise;
    } catch (err) {
      this.activeDecodes.delete(decodePromise);
      this.stats.decodeErrors += 1;
      this._emit('decode-error', {
        index,
        seq,
        error: err && err.message ? err.message : String(err),
      });
      return { index, seq, committed: false, source: 'decode', error: err };
    }
    this.activeDecodes.delete(decodePromise);

    // 代次守卫：晚于本次定位才完成的解码，一律不得上画布。
    // 同时校验 entry.index，防止解码器返回错帧。
    if (seq !== this.navSeq || this.targetIndex !== index || entry.index !== index) {
      this.stats.staleDiscarded += 1;
      this.registry.close(entry, 'stale-late-completion');
      this._emit('stale-discard', {
        index,
        seq,
        currentSeq: this.navSeq,
        targetIndex: this.targetIndex,
        reason: seq !== this.navSeq ? 'newer-navigation' : 'target-changed',
      });
      return { index, seq, committed: false, stale: true, source: 'decode' };
    }

    this._commit({ index, entry }, seq, 'decode');
    this._schedulePrefetch(index);
    return this._result(index, seq, true, 'decode');
  }

  /** 上一帧 / 下一帧的便捷封装（边界处钳制，不循环）。 */
  prev() {
    const base = this.targetIndex === null ? 0 : this.targetIndex;
    return this.goto(base - 1);
  }

  next() {
    const base = this.targetIndex === null ? -1 : this.targetIndex;
    return this.goto(base + 1);
  }

  _commit(held, seq, source) {
    const prevCurrent = this.current;
    this.current = held;
    this.stats.commits += 1;

    // 先把新位图画到画布，再释放旧当前帧；两次账本变更之间 live 峰值为 2。
    this._paint(held.entry.bitmap);

    if (prevCurrent && prevCurrent.entry !== held.entry && !prevCurrent.entry.closed) {
      this.registry.close(prevCurrent.entry, `replaced-by-frame-${held.index}`);
    }

    this._emit('commit', {
      index: held.index,
      seq,
      source,
      heldLive: this.registry.liveCount,
      heldEntries: this.registry.heldEntries(),
    });
  }

  _paint(bitmap) {
    const width = this.canvas.width || bitmap.width || 240;
    const height = this.canvas.height || bitmap.height || 160;
    try {
      this.ctx.imageSmoothingEnabled = true;
    } catch {
      // 某些测试替身没有该属性的 setter
    }
    this.ctx.clearRect(0, 0, width, height);
    this.ctx.drawImage(bitmap, 0, 0, width, height);
    this.lastPaintedIndex = this.current ? this.current.index : null;
    this._emit('paint', {
      paintedIndex: this.current ? this.current.index : null,
      width,
      height,
    });
  }

  _schedulePrefetch(index) {
    if (this.frameCount === null || this.frameCount === undefined) return;
    const nextIndex = index + 1;
    if (nextIndex >= this.frameCount) return;
    if (this.prefetch && this.prefetch.index === nextIndex) return;

    // 任何旧预取都先释放（正常情况下在 goto 路径已清理）。
    this._clearPrefetch('replace-prefetch');

    const seq = this.navSeq;
    this.stats.prefetchesStarted += 1;
    const decodePromise = this.decoder.decode(nextIndex);
    this.activeDecodes.add(decodePromise);

    decodePromise
      .then((entry) => {
        this.activeDecodes.delete(decodePromise);
        // 预取返回时若已有更新的定位，这份位图属于过期工作，立即释放。
        if (this.disposed || seq !== this.navSeq) {
          this.registry.close(entry, this.disposed ? 'dispose' : 'stale-prefetch');
          return;
        }
        // 若目标帧已经被其它路径提交为 current，则无需再保留预取。
        if (this.current && this.current.index === nextIndex) {
          this.registry.close(entry, 'prefetch-already-current');
          return;
        }
        this.prefetch = { index: nextIndex, entry };
        this.stats.prefetchAdopted += 1;
        this._emit('prefetch-ready', {
          index: nextIndex,
          heldLive: this.registry.liveCount,
          peakLive: this.registry.peakLive,
        });
      })
      .catch((err) => {
        this.activeDecodes.delete(decodePromise);
        this.stats.decodeErrors += 1;
        this._emit('decode-error', {
          index: nextIndex,
          phase: 'prefetch',
          error: err && err.message ? err.message : String(err),
        });
      });
  }

  _clearPrefetch(reason) {
    if (!this.prefetch) return;
    const held = this.prefetch;
    this.prefetch = null;
    this.stats.prefetchEvicted += 1;
    this.registry.close(held.entry, reason);
  }

  /** 等待所有在途解码（含预取）结束。测试 / 场景编排使用。 */
  async whenIdle(options = {}) {
    const timeoutMs = options.timeoutMs ?? 15000;
    const started = Date.now();
    while (this.activeDecodes.size > 0) {
      if (Date.now() - started > timeoutMs) {
        throw new Error(
          `FrameReader.whenIdle 超时：仍有 ${this.activeDecodes.size} 个在途解码`
        );
      }
      await Promise.allSettled(Array.from(this.activeDecodes));
      // 让解码完成后的 Promise 反应（提交 / 关闭）执行完毕。
      await Promise.resolve();
      await Promise.resolve();
    }
    return this.getState();
  }

  dispose() {
    if (this.disposed) return;
    this.disposed = true;
    this.stats.disposed += 1;
    // 递增代次，使所有在途解码回来后走过期释放分支。
    this.navSeq += 1;
    if (this.current) {
      this.registry.close(this.current.entry, 'dispose');
      this.current = null;
    }
    this._clearPrefetch('dispose');
    this.targetIndex = null;
    this._emit('dispose', { liveCount: this.registry.liveCount });
  }

  _result(index, seq, committed, source) {
    return { index, seq, committed, source };
  }

  getState() {
    return {
      reader: 'FrameReader',
      disposed: this.disposed,
      frameCount: this.frameCount,
      targetIndex: this.targetIndex,
      currentIndex: this.current ? this.current.index : null,
      prefetchIndex: this.prefetch ? this.prefetch.index : null,
      navSeq: this.navSeq,
      activeDecodes: this.activeDecodes.size,
      maxKept: this.maxKept,
      stats: { ...this.stats },
      registry: this.registry.snapshot(),
    };
  }
}
