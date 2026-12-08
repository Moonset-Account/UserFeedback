// NaiveFrameReader —— 题面所描述的“朴素实现”基线（故意保留缺陷）。
//
// 缺陷 1（竞态）：没有导航代次守卫，谁最后解码完成谁就上画布，
//   因此 45 帧逆序完成时，最后完成的旧帧会覆盖最后一次定位。
// 缺陷 2（内存）：每张已完成位图都放入 Map 永久保留，从不 close()，
//   因此 32 帧跨越后 32 张位图全部仍在解码内存中。
//
// 该类仅用于对照实验与“测试是否真的能抓住缺陷”的判别验证，
// 产品入口（index.html）默认使用 FrameReader。

export class NaiveFrameReader {
  constructor(opts) {
    if (!opts || !opts.canvas) throw new Error('NaiveFrameReader 需要 canvas');
    if (!opts.decoder || typeof opts.decoder.decode !== 'function') {
      throw new Error('NaiveFrameReader 需要 decoder.decode(index)');
    }
    this.canvas = opts.canvas;
    this.ctx = opts.ctx || this.canvas.getContext('2d');
    this.decoder = opts.decoder;
    this.registry = opts.registry || null;
    this.frameCount =
      opts.frameCount === undefined || opts.frameCount === null
        ? (this.decoder.frameCount ?? null)
        : opts.frameCount;

    /** @type {Map<number, {index:number, entry:object}>} */
    this.bitmapCache = new Map();
    this.current = null;
    this.targetIndex = null;
    this.navSeq = 0;

    this.stats = {
      navigations: 0,
      paints: 0,
      cachePeak: 0,
      errors: 0,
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

  async goto(rawIndex) {
    const index = this.clampIndex(rawIndex);
    this.navSeq += 1;
    this.targetIndex = index;
    this.stats.navigations += 1;

    let entry;
    try {
      entry = await this.decoder.decode(index);
    } catch (err) {
      this.stats.errors += 1;
      throw err;
    }

    // 缺陷 2：无条件留存每一张已完成位图。
    this.bitmapCache.set(index, { index, entry });
    this.stats.cachePeak = Math.max(this.stats.cachePeak, this.bitmapCache.size);

    // 缺陷 1：无条件绘制“最后完成”的帧，不检查它是否对应当前定位。
    this.current = { index, entry };
    this._paint(entry.bitmap);
    this.stats.paints += 1;
    return { index, paintedIndex: index, cacheSize: this.bitmapCache.size };
  }

  _paint(bitmap) {
    const width = this.canvas.width || bitmap.width || 240;
    const height = this.canvas.height || bitmap.height || 160;
    this.ctx.clearRect(0, 0, width, height);
    this.ctx.drawImage(bitmap, 0, 0, width, height);
  }

  /** 仅用于对照实验结束后的清理（不是修复逻辑）：释放全部滞留位图。 */
  releaseAll(reason = 'baseline-cleanup') {
    for (const held of this.bitmapCache.values()) {
      if (this.registry) {
        this.registry.close(held.entry, reason);
      } else if (held.entry && typeof held.entry.bitmap.close === 'function') {
        held.entry.bitmap.close();
      }
    }
    this.bitmapCache.clear();
    this.current = null;
  }

  getState() {
    return {
      reader: 'NaiveFrameReader',
      frameCount: this.frameCount,
      targetIndex: this.targetIndex,
      currentIndex: this.current ? this.current.index : null,
      cacheSize: this.bitmapCache.size,
      navSeq: this.navSeq,
      stats: { ...this.stats },
      registry: this.registry ? this.registry.snapshot() : null,
    };
  }
}
