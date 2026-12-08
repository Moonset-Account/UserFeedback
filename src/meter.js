// 传输字节计量：只统计链路上实际收到的帧字节数（含被拒绝的坏帧/重复帧），
// 与“被接受的新读数 × 16”是两个独立口径，用于核验题面的 4352 vs 512。

export class WireMeter {
  constructor() {
    this.reset();
  }

  reset() {
    this.bytes = 0;       // 实际收到的帧字节总数
    this.frames = 0;      // 收到的更新帧数
    this.series = [];     // 每个更新点之后的累计字节
  }

  /** 登记一个到达的更新帧，返回该帧字节数。 */
  receive(frame, meta = {}) {
    const size = frame && typeof frame.length === 'number' ? frame.length : 0;
    this.bytes += size;
    this.frames += 1;
    this.series.push({
      index: meta.index ?? this.frames,
      delta: size,
      bytes: this.bytes,
    });
    return size;
  }
}

/** 汇总一组帧描述符的字节总量。 */
export function totalFrameBytes(frames) {
  return frames.reduce((sum, f) => sum + (f && f.size != null ? f.size : (f && f.length) || 0), 0);
}

/** 人类可读字节数。 */
export function formatBytes(n) {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(2)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}
