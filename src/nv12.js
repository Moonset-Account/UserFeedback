// src/nv12.js
// 合成 NV12 帧的生成与逐平面访问。仅使用确定性数学生成，无外部数据。
//
// NV12 内存布局（单 plane 交错）：
//   [0, W*H)                 Y 平面，逐行排列，行跨度 = W
//   [W*H, W*H + W*H/2)       色度平面，(H/2) 行，每行 W 字节，
//                            每个 2x2 亮度块对应 (U,V) 两个字节
//
// 本项目所有帧固定为 64x48。

export const FRAME_WIDTH = 64;
export const FRAME_HEIGHT = 48;

/**
 * 确定性伪随机：基于 (x, y, seed) 生成稳定的 [0,255] 整数。
 * 不使用 Math.random，保证刷新页面后测试可复现。
 */
export function deterministicByte(x, y, seed) {
  let h = (x * 374761393 + y * 668265263 + seed * 2246822519) >>> 0;
  h = (h ^ (h >>> 13)) >>> 0;
  h = Math.imul(h, 1274126177) >>> 0;
  h = (h ^ (h >>> 16)) >>> 0;
  return h & 0xff;
}

/**
 * 生成一帧合成 NV12 数据。
 *
 * 亮度 Y 取水平/垂直梯度加确定性扰动，便于肉眼辨认朝向与镜像；
 * 色度 (U,V) 让每个 2x2 块都有唯一可辨认的颜色，相邻色度块颜色差异明显，
 * 这样“取到另一侧颜色”的 bug 在放大标注时会立刻显现。
 *
 * @param {number} seed 帧种子（双帧使用不同种子，保证 U/V 不同）
 * @param {number} [w=FRAME_WIDTH]
 * @param {number} [h=FRAME_HEIGHT]
 * @returns {{width:number,height:number,data:Uint8Array,seed:number}}
 */
export function createSyntheticFrame(seed, w = FRAME_WIDTH, h = FRAME_HEIGHT) {
  if (w % 2 !== 0 || h % 2 !== 0) {
    throw new Error(`NV12 要求偶数尺寸，收到 ${w}x${h}`);
  }
  const data = new Uint8Array(w * h * 3 / 2);

  // --- Y 平面：可辨认的坐标梯度 + 轻微扰动 ---
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const gradient = (x * 2 + y * 3) & 0xff;
      const noise = (deterministicByte(x, y, seed) >> 5) & 0x07; // 0..7 小扰动
      data[y * w + x] = (gradient + noise) & 0xff;
    }
  }

  // --- 交错 UV 平面：每个色度块唯一颜色 ---
  const chromaRows = h / 2;
  const uvBase = w * h;
  for (let cy = 0; cy < chromaRows; cy++) {
    for (let cx = 0; cx < w / 2; cx++) {
      // U 随色度列变化、V 随色度行变化，并叠加帧种子扰动，
      // 使得两帧、左右两侧的色度块在屏幕上颜色均不同。
      const u = (cx * 14 + deterministicByte(cx, cy, seed ^ 0x5a)) & 0xff;
      const v = (cy * 18 + deterministicByte(cx, cy, seed ^ 0xa5)) & 0xff;
      const offset = uvBase + cy * w + cx * 2;
      data[offset] = u;
      data[offset + 1] = v;
    }
  }

  return { width: w, height: h, data, seed: seed >>> 0 };
}

/** 生成时间戳相同的一对合成帧（两帧内容不同，模拟双目/双路显微画面）。 */
export function createFramePair(seedA = 11, seedB = 23) {
  return {
    timestamp: 1_700_000_000_000, // 两帧共享同一时间戳
    frameA: createSyntheticFrame(seedA),
    frameB: createSyntheticFrame(seedB),
  };
}

/** Y 平面字节偏移。 */
export function yOffset(x, y, w = FRAME_WIDTH) {
  return y * w + x;
}

/** 色度平面中某色度块 (cx, cy) 的 U 字节偏移（V 在其后 1 字节）。 */
export function uvOffset(cx, cy, w = FRAME_WIDTH, h = FRAME_HEIGHT) {
  return w * h + cy * w + cx * 2;
}

/**
 * 取某像素所属 2x2 色度块的原始 U/V（含跨块边界的正确归属）。
 * 色度样本坐标是亮度坐标向下取整除以 2 —— 这正是放大标注时
 * 必须严格遵守的映射，不能使用相邻块或另一帧的色度。
 */
export function readPixelYUV(frame, x, y) {
  const { width: w, height: h, data } = frame;
  if (x < 0 || y < 0 || x >= w || y >= h) {
    throw new RangeError(`像素 (${x},${y}) 超出 ${w}x${h} 帧边界`);
  }
  const cx = x >> 1;
  const cy = y >> 1;
  const uv = uvOffset(cx, cy, w, h);
  return { y: data[yOffset(x, y, w)], u: data[uv], v: data[uv + 1] };
}
