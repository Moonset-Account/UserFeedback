/*
 * redact-core.js — 像素级精确遮盖核心逻辑（纯函数，无 DOM、无网络、无存储）。
 *
 * 规则（题面）：
 *  - 预览图以 CSS 坐标标出不可公开的半开矩形 [x0,x1) × [y0,y1)。
 *  - 导出像素图倍率 s ∈ {1, 1.25, 1.5}。
 *  - 每个与私有矩形有“正面积相交”的物理像素必须被完全遮盖；
 *    其余像素颜色必须逐点保持不变（不允许把整个外接矩形涂掉保险）。
 *
 * 数学模型：
 *  - 倍率 s = p/q（1=1/1，1.25=5/4，1.5=3/2）。
 *  - 物理像素 (i,j) 在 CSS 坐标系中覆盖半开区域
 *      [i*q/p, (i+1)*q/p) × [j*q/p, (j+1)*q/p)。
 *  - 像素 (i,j) 与矩形相交面积 > 0 当且仅当：
 *      (i+1)*q > x0*p 且 i*q < x1*p 且 (j+1)*q > y0*p 且 j*q < y1*p
 *    且矩形本身面积 > 0。
 *
 * 浮点处理：比较使用绝对容差 EPS（CSS 像素单位）。|坐标| ≤ 1e6 时，
 * x*p / i*q 的浮点误差远小于 EPS；与像素边界距离 < EPS 的边被视为“贴边”，
 * 即相交面积按 0 处理。
 */
(function (root, factory) {
  const api = factory();
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  } else {
    root.RedactCore = api;
  }
})(typeof self !== 'undefined' ? self : globalThis, function () {
  'use strict';

  const SCALES = {
    '1':    { p: 1, q: 1 },
    '1.25': { p: 5, q: 4 },
    '1.5':  { p: 3, q: 2 },
  };

  const EPS = 1e-9;

  function scaleSpec(scale) {
    const spec = SCALES[String(scale)];
    if (!spec) {
      throw new Error('不支持的导出倍率: ' + scale + '（仅支持 1 / 1.25 / 1.5）');
    }
    return spec;
  }

  function isPositiveRect(rect) {
    return (
      rect.x1 - rect.x0 > EPS &&
      rect.y1 - rect.y0 > EPS
    );
  }

  /* 物理像素 (px,py) 是否与半开矩形有正面积相交。 */
  function pixelIntersectsRect(px, py, rect, scale) {
    const spec = scaleSpec(scale);
    const p = spec.p, q = spec.q;
    if (!isPositiveRect(rect)) return false;
    return (
      (px + 1) * q - rect.x0 * p > EPS &&
      rect.x1 * p - px * q > EPS &&
      (py + 1) * q - rect.y0 * p > EPS &&
      rect.y1 * p - py * q > EPS
    );
  }

  /*
   * 计算被矩形覆盖的物理像素闭区间 {x0,y0,x1,y1}（含端点）。
   * 矩形与任何像素都无正面积相交时返回 null。
   * 不做图像边界裁剪，调用方按需裁剪。
   */
  function coveredPixelRange(rect, scale) {
    const spec = scaleSpec(scale);
    const p = spec.p, q = spec.q;
    if (!isPositiveRect(rect)) return null;
    // i 需满足 (i+1)*q > x0*p + EPS 且 i*q < x1*p - EPS
    const iMin = Math.floor((rect.x0 * p + EPS) / q);
    const iMax = Math.ceil((rect.x1 * p - EPS) / q) - 1;
    const jMin = Math.floor((rect.y0 * p + EPS) / q);
    const jMax = Math.ceil((rect.y1 * p - EPS) / q) - 1;
    if (iMin > iMax || jMin > jMax) return null;
    return { x0: iMin, y0: jMin, x1: iMax, y1: jMax };
  }

  /*
   * 对图像应用遮盖。不修改入参，返回新图像。
   * image: { width, height, data: Uint8ClampedArray(RGBA) }
   * fill:  [r,g,b,a]
   * 返回 { width, height, data, paintedPixels }（paintedPixels 含重叠重复计数）。
   */
  function applyRedaction(image, rects, scale, fill) {
    scaleSpec(scale); // 提前校验倍率
    const w = image.width, h = image.height;
    const out = new Uint8ClampedArray(image.data);
    const f = fill || [0, 0, 0, 255];
    let painted = 0;
    for (const rect of rects) {
      const range = coveredPixelRange(rect, scale);
      if (!range) continue;
      const x0 = Math.max(0, range.x0), y0 = Math.max(0, range.y0);
      const x1 = Math.min(w - 1, range.x1), y1 = Math.min(h - 1, range.y1);
      if (x0 > x1 || y0 > y1) continue;
      for (let y = y0; y <= y1; y++) {
        let idx = (y * w + x0) * 4;
        for (let x = x0; x <= x1; x++) {
          out[idx] = f[0];
          out[idx + 1] = f[1];
          out[idx + 2] = f[2];
          out[idx + 3] = f[3];
          idx += 4;
        }
      }
      painted += (x1 - x0 + 1) * (y1 - y0 + 1);
    }
    return { width: w, height: h, data: out, paintedPixels: painted };
  }

  /*
   * 独立逐像素核验（暴力路径，与 coveredPixelRange 不同的实现路径，互为交叉验证）：
   *  - leaked：与某矩形正面积相交、但导出图中不是遮盖色的像素（“本应遮住却露出”）。
   *  - corrupted：与所有矩形都不相交、但导出图中颜色被改动的像素（“误伤”）。
   * 返回计数及前 20 个样本坐标。
   */
  function verifyRedaction(original, exported, rects, scale, fill) {
    scaleSpec(scale);
    if (original.width !== exported.width || original.height !== exported.height) {
      throw new Error('原图与导出图尺寸不一致');
    }
    const w = original.width, h = original.height;
    const f = fill || [0, 0, 0, 255];
    const leaked = [];
    const corrupted = [];
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        const idx = (y * w + x) * 4;
        let should = false;
        for (let k = 0; k < rects.length; k++) {
          if (pixelIntersectsRect(x, y, rects[k], scale)) { should = true; break; }
        }
        const r = exported.data[idx], g = exported.data[idx + 1];
        const b = exported.data[idx + 2], a = exported.data[idx + 3];
        if (should) {
          if (r !== f[0] || g !== f[1] || b !== f[2] || a !== f[3]) {
            leaked.push({ x: x, y: y });
          }
        } else {
          if (r !== original.data[idx] || g !== original.data[idx + 1] ||
              b !== original.data[idx + 2] || a !== original.data[idx + 3]) {
            corrupted.push({ x: x, y: y });
          }
        }
      }
    }
    return {
      leakedCount: leaked.length,
      corruptedCount: corrupted.length,
      leaked: leaked.slice(0, 20),
      corrupted: corrupted.slice(0, 20),
    };
  }

  /* 确定性合成测试图：每个像素颜色唯一可复现，便于逐点比对。 */
  function makeTestImage(width, height) {
    const data = new Uint8ClampedArray(width * height * 4);
    for (let y = 0; y < height; y++) {
      for (let x = 0; x < width; x++) {
        const idx = (y * width + x) * 4;
        data[idx] = x & 255;
        data[idx + 1] = y & 255;
        data[idx + 2] = (x * 7 + y * 13) & 255;
        data[idx + 3] = 255;
      }
    }
    return { width: width, height: height, data: data };
  }

  /* 确定性伪随机数（mulberry32），用于可复现的排列生成。 */
  function mulberry32(seed) {
    let t = seed >>> 0;
    return function () {
      t = (t + 0x6D2B79F5) >>> 0;
      let r = Math.imul(t ^ (t >>> 15), 1 | t);
      r = (r + Math.imul(r ^ (r >>> 7), 61 | r)) ^ r;
      return ((r ^ (r >>> 14)) >>> 0) / 4294967296;
    };
  }

  /*
   * 生成 count 个相邻/部分重叠的标记矩形（CSS 坐标，半开）。
   * 网格布局 + 抖动 + 超出 cell 的尺寸，使相邻矩形必然相邻或重叠。
   */
  function makeClusteredRects(seed, count, cssW, cssH) {
    const rnd = mulberry32(seed);
    const cols = Math.max(1, Math.ceil(Math.sqrt(count * cssW / cssH)));
    const rows = Math.max(1, Math.ceil(count / cols));
    const cw = cssW / cols, ch = cssH / rows;
    const rects = [];
    for (let k = 0; k < count; k++) {
      const c = k % cols, r = Math.floor(k / cols);
      const x0 = c * cw + rnd() * cw * 0.2;
      const y0 = r * ch + rnd() * ch * 0.2;
      const w = cw * (0.6 + rnd() * 0.7);
      const h = ch * (0.6 + rnd() * 0.7);
      rects.push({
        x0: x0,
        y0: y0,
        x1: Math.min(cssW, x0 + w),
        y1: Math.min(cssH, y0 + h),
      });
    }
    return rects;
  }

  return {
    EPS: EPS,
    scaleSpec: scaleSpec,
    pixelIntersectsRect: pixelIntersectsRect,
    coveredPixelRange: coveredPixelRange,
    applyRedaction: applyRedaction,
    verifyRedaction: verifyRedaction,
    makeTestImage: makeTestImage,
    mulberry32: mulberry32,
    makeClusteredRects: makeClusteredRects,
  };
});
