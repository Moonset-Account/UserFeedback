// 纯函数：关键帧与位姿插值。不依赖 DOM，可在虚拟时间下确定性测试。

/**
 * 按可见时间 t 在关键帧序列中插值。
 * 关键帧 [{ t, x, y }] 必须按 t 升序；t 落在区间外时钳制到首/末帧，
 * 不回绕、不外推。
 */
export function samplePose(keyframes, t) {
  if (!Array.isArray(keyframes) || keyframes.length === 0) {
    throw new Error('keyframes must be a non-empty array');
  }
  if (keyframes.length === 1 || t <= keyframes[0].t) {
    const k = keyframes[0];
    return { t: k.t, x: k.x, y: k.y };
  }
  const last = keyframes[keyframes.length - 1];
  if (t >= last.t) {
    return { t: last.t, x: last.x, y: last.y };
  }
  for (let i = 0; i < keyframes.length - 1; i++) {
    const a = keyframes[i];
    const b = keyframes[i + 1];
    if (t >= a.t && t <= b.t) {
      const span = b.t - a.t;
      const p = span === 0 ? 0 : (t - a.t) / span;
      return {
        t,
        x: a.x + (b.x - a.x) * p,
        y: a.y + (b.y - a.y) * p,
      };
    }
  }
  // 理论上不可达：上面已覆盖区间内与两端钳制。
  return { t: last.t, x: last.x, y: last.y };
}

/**
 * 构造等间距水平运动关键帧（合成测试数据，无外部输入）。
 * t: 0..rangeMs，每 stepMs 一帧，x 从 x0 到 x1，y 固定。
 */
export function makeLinearKeyframes({
  rangeMs = 2000,
  stepMs = 200,
  x0 = 20,
  x1 = 220,
  y = 60,
} = {}) {
  const frames = [];
  const steps = Math.round(rangeMs / stepMs);
  for (let i = 0; i <= steps; i++) {
    const t = i * stepMs;
    const p = i / steps;
    frames.push({ t, x: x0 + (x1 - x0) * p, y });
  }
  return frames;
}
