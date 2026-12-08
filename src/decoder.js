// 实际颜色解码器：输入是预览画布 getImageData() 得到的真实 RGBA 像素，
// 输出每个纹理槽位被颜色证据命中的像素数与“其它”像素数。
// 解码器不读取窗口状态、不接收“当前应该显示谁”的提示——它只看颜色，
// 这正是题面“32 步回放每步按实际颜色检查”的落点。

import { TEXTURE_COUNT, MATCH_THRESHOLD } from './config.js';
import { SIGNATURES } from './palette.js';

const QUANT_BITS = 5; // 每通道量化到 32 级
const QUANT_STEP = 1 << (8 - QUANT_BITS); // 8
const LUT_SIZE = 1 << (QUANT_BITS * 3); // 32768

// 为固定签名表构建“量化颜色 -> 纹理 id”查找表。
// 对每个量化桶用桶中心找最近签名；距离超过阈值则记为 -1（非纹理颜色）。
export function buildColorLut(signatures = SIGNATURES, threshold = MATCH_THRESHOLD) {
  const lut = new Int8Array(LUT_SIZE).fill(-1);
  const limit2 = threshold * threshold;
  for (let key = 0; key < LUT_SIZE; key += 1) {
    const qr = (key >> (QUANT_BITS * 2)) & ((1 << QUANT_BITS) - 1);
    const qg = (key >> QUANT_BITS) & ((1 << QUANT_BITS) - 1);
    const qb = key & ((1 << QUANT_BITS) - 1);
    const r = qr * QUANT_STEP + (QUANT_STEP >> 1);
    const g = qg * QUANT_STEP + (QUANT_STEP >> 1);
    const b = qb * QUANT_STEP + (QUANT_STEP >> 1);
    let bestId = -1;
    let bestD2 = limit2; // 严格小于才算命中
    for (const sig of signatures) {
      const dr = r - sig.r;
      const dg = g - sig.g;
      const db = b - sig.b;
      const d2 = dr * dr + dg * dg + db * db;
      if (d2 < bestD2) {
        bestD2 = d2;
        bestId = sig.id;
      }
    }
    lut[key] = bestId;
  }
  return lut;
}

export const COLOR_LUT = buildColorLut();

export function quantizeKey(r, g, b) {
  return ((r >> (8 - QUANT_BITS)) << (QUANT_BITS * 2))
    | ((g >> (8 - QUANT_BITS)) << QUANT_BITS)
    | (b >> (8 - QUANT_BITS));
}

// 解码一帧真实像素。imageData 形如 { width, height, data: Uint8ClampedArray }。
export function decodeImageData(imageData, lut = COLOR_LUT, textureCount = TEXTURE_COUNT) {
  const { width, height, data } = imageData;
  const counts = new Array(textureCount).fill(0);
  let other = 0;
  let alphaOpaque = 0;
  const pixelCount = width * height;
  for (let p = 0; p < pixelCount; p += 1) {
    const i = p * 4;
    const r = data[i];
    const g = data[i + 1];
    const b = data[i + 2];
    const a = data[i + 3];
    if (a === 255) alphaOpaque += 1;
    const id = lut[quantizeKey(r, g, b)];
    if (id >= 0) counts[id] += 1;
    else other += 1;
  }
  const area = counts.reduce((sum, c) => sum + c, 0);
  return {
    width,
    height,
    total: pixelCount,
    counts,
    area, // 被解码为八张纹理颜色证据的像素总数（px²）
    other, // 未命中任何纹理家族的像素（如预览底色、边缘）
    alphaOpaque,
  };
}

// 直接对单个 RGB 颜色做最近签名判定（测试与调试用，不走量化 LUT）。
export function classifyColorExact(r, g, b, signatures = SIGNATURES, threshold = MATCH_THRESHOLD) {
  let bestId = -1;
  let bestD2 = threshold * threshold;
  for (const sig of signatures) {
    const dr = r - sig.r;
    const dg = g - sig.g;
    const db = b - sig.b;
    const d2 = dr * dr + dg * dg + db * db;
    if (d2 < bestD2) {
      bestD2 = d2;
      bestId = sig.id;
    }
  }
  return bestId;
}
