/**
 * 底片绘制与表面缓存（浏览器 DOM/Canvas 层）。
 *
 * 性能架构（对应题面 24 次平移重建 24 次的缺陷）：
 *  - 每种真实 CSS 尺寸的底片只光栅化一次，缓存为独立 canvas 表面
 *    （PlateLibrary：31×17 与 36×15 各一个）；
 *  - 平移只更新运动包装层的 CSS transform（translate3d + 四分之一像素），
 *    不触碰 canvas 位图、不重建、不重绘；
 *  - 中点改尺寸只是在两个缓存表面之间切换显示；
 *  - 因此无论 24 还是 37 次平移、是否重复播放，预览底片表面的实际
 *    构建/重绘次数恒为 2（初次尺寸 + 中途新尺寸各一次）。
 *
 * 导出是独立的临时物理画布，按 round(w*scale)×round(h*scale) 建画布，
 * 校准色按物理整数矩形绘制，不影响预览表面计数。
 */

import {
  CALIBRATION_COLOR,
  calibrationCssRect,
  calibrationPhysicalRect,
} from './plate-core.js';

/** 模块级计数：预览底片表面真实执行矢量绘制的次数（应恒等于不同尺寸数 2）。 */
export const paintStats = { platePaintCalls: 0, exportPaintCalls: 0 };

function fillRect(ctx, x, y, w, h, color) {
  ctx.fillStyle = color;
  ctx.fillRect(x, y, w, h);
}

/** 底片基色铺满（调用方坐标系；导出时在 identity 下按物理 W×H 调用）。 */
export function paintFilmBase(ctx, width, height) {
  ctx.clearRect(0, 0, width, height);
  fillRect(ctx, 0, 0, width, height, '#151722');
}

/**
 * 合成底片画面装饰（齿孔 + 合成风景 + 外描边），不含基色填充与校准色块。
 * 坐标系由调用方决定：屏幕底板用 CSS 坐标+dpr 变换；导出用 scale(scale)。
 * 所有几何按给定 width/height 整数对齐。
 */
export function paintFilmDecor(ctx, width, height) {
  // 上下齿孔带（各 2px），齿孔为整数对齐的小矩形
  fillRect(ctx, 0, 0, width, 2, '#0d0e16');
  fillRect(ctx, 0, height - 2, width, 2, '#0d0e16');
  ctx.fillStyle = '#2c2f42';
  for (let x = 2; x + 2 <= width - 1; x += 4) {
    ctx.fillRect(x, 0, 2, 1);
    ctx.fillRect(x, height - 1, 2, 1);
  }

  // 中间画面框（合成风景：天空 + 地平线 + 太阳 + 三角山影）
  const fx = 2;
  const fy = 3;
  const fw = width - 4;
  const fh = height - 6;
  if (fw >= 6 && fh >= 6) {
    const sky = ctx.createLinearGradient(0, fy, 0, fy + fh);
    sky.addColorStop(0, '#33467e');
    sky.addColorStop(1, '#7d93c9');
    fillRect(ctx, fx, fy, fw, fh, sky);

    // 太阳（整数像素圆近似：方块+中心）
    const sunX = fx + Math.max(2, Math.round(fw * 0.68));
    const sunY = fy + Math.max(1, Math.round(fh * 0.32));
    ctx.fillStyle = '#ffd76a';
    ctx.fillRect(sunX - 1, sunY - 1, 3, 3);
    ctx.fillRect(sunX, sunY - 2, 1, 1);
    ctx.fillRect(sunX, sunY + 2, 1, 1);
    ctx.fillRect(sunX - 2, sunY, 1, 1);
    ctx.fillRect(sunX + 2, sunY, 1, 1);

    // 山影（确定性折线三角，整数坐标）
    ctx.fillStyle = '#20263f';
    const baseY = fy + fh - 1;
    ctx.beginPath();
    ctx.moveTo(fx, baseY + 1);
    ctx.lineTo(fx + Math.round(fw * 0.35), fy + Math.round(fh * 0.45));
    ctx.lineTo(fx + Math.round(fw * 0.7), baseY + 1);
    ctx.closePath();
    ctx.fill();
    ctx.fillStyle = '#14182b';
    ctx.beginPath();
    ctx.moveTo(fx + Math.round(fw * 0.45), baseY + 1);
    ctx.lineTo(fx + Math.round(fw * 0.8), fy + Math.round(fh * 0.3));
    ctx.lineTo(fx + fw, baseY + 1);
    ctx.closePath();
    ctx.fill();

    // 画面框细线
    ctx.strokeStyle = 'rgba(255,255,255,0.35)';
    ctx.lineWidth = 1;
    ctx.strokeRect(fx + 0.5, fy + 0.5, fw - 1, fh - 1);
  }

  // 底片外描边
  ctx.strokeStyle = '#000000';
  ctx.lineWidth = 1;
  ctx.strokeRect(0.5, 0.5, width - 1, height - 1);
}

/** 右下角校准色实心矩形（最后绘制，保证不被画面元素覆盖）。 */
export function paintCalibrationPatch(ctx, calRect) {
  fillRect(ctx, calRect.x, calRect.y, calRect.w, calRect.h,
    `rgb(${CALIBRATION_COLOR.r},${CALIBRATION_COLOR.g},${CALIBRATION_COLOR.b})`);
}

/** 完整绘制一张底片（屏幕缓存表面使用）。 */
export function drawNegativeArt(ctx, width, height, calRect) {
  paintFilmBase(ctx, width, height);
  paintFilmDecor(ctx, width, height);
  paintCalibrationPatch(ctx, calRect);
}

/** 在给定 canvas 上按 CSS 尺寸与 dpr 重建底片表面（唯一的预览底片绘制入口）。 */
export function paintPlateSurface(canvas, size, dpr) {
  const { width: w, height: h } = size;
  const backingW = Math.max(1, Math.round(w * dpr));
  const backingH = Math.max(1, Math.round(h * dpr));
  // 赋值 width/height 会重建位图并清空状态 —— 这正是“重建重绘”的计数点。
  canvas.width = backingW;
  canvas.height = backingH;
  canvas.style.width = `${w}px`;
  canvas.style.height = `${h}px`;
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  drawNegativeArt(ctx, w, h, calibrationCssRect(w, h));
  paintStats.platePaintCalls += 1;
  return { backingW, backingH };
}

/**
 * 底片表面缓存库：每种尺寸 key 只构建一次，之后永久复用同一 canvas。
 * builds 记录每一次真实构建（页面会话内预算应恰为 2）。
 */
export class PlateLibrary {
  constructor({ dpr = Math.min(globalThis.devicePixelRatio || 1, 3) } = {}) {
    this.dpr = dpr;
    this.cache = new Map();
    this.builds = [];
  }

  keyFor(size) {
    return `${size.width}×${size.height}`;
  }

  /** 取得（必要时构建）某尺寸的缓存底片 canvas。 */
  get(size) {
    const key = this.keyFor(size);
    let entry = this.cache.get(key);
    if (!entry) {
      const canvas = document.createElement('canvas');
      canvas.className = 'plate-canvas';
      canvas.dataset.plateSize = key;
      canvas.setAttribute('aria-hidden', 'true');
      const backing = paintPlateSurface(canvas, size, this.dpr);
      entry = { key, size: { ...size }, canvas, ...backing };
      this.cache.set(key, entry);
      this.builds.push(Object.freeze({
        seq: this.builds.length + 1,
        key,
        width: size.width,
        height: size.height,
        backingWidth: backing.backingW,
        backingHeight: backing.backingH,
      }));
    }
    return entry;
  }

  has(size) {
    return this.cache.has(this.keyFor(size));
  }

  get buildCount() {
    return this.builds.length;
  }
}

/**
 * 渲染导出物理画布。
 * 画布尺寸严格为 round(cssW*scale) × round(cssH*scale)；
 * 主体按倍率缩放绘制，校准色使用物理整数安全矩形直接绘制。
 * 返回 canvas 与布局信息，供像素核验与下载。
 */
export function renderExportCanvas(cssWidth, cssHeight, scale) {
  const physical = calibrationPhysicalRect(cssWidth, cssHeight, scale);
  const canvas = document.createElement('canvas');
  canvas.width = physical.W;
  canvas.height = physical.H;
  const ctx = canvas.getContext('2d');

  // 1) identity 下用底片基色铺满整张物理画布（覆盖取整产生的小数余量，
  //    保证导出图四角不透明、无空白边）。
  paintFilmBase(ctx, physical.W, physical.H);

  // 2) 主体装饰以 CSS 坐标为设计系按倍率缩放绘制（不含校准色块）。
  ctx.save();
  ctx.scale(scale, scale);
  paintFilmDecor(ctx, cssWidth, cssHeight);
  ctx.restore();

  // 3) 校准色使用物理整数像素安全矩形，identity 下实心填充，可逐点核验。
  paintCalibrationPatch(ctx, physical);

  paintStats.exportPaintCalls += 1;
  return { canvas, layout: physical };
}

/** 读取 canvas 上某整数设备像素的 RGBA。 */
export function samplePixel(canvas, x, y) {
  const ctx = canvas.getContext('2d');
  const data = ctx.getImageData(x, y, 1, 1).data;
  return { r: data[0], g: data[1], b: data[2], a: data[3] };
}

/**
 * 逐像素核验一个矩形是否全部等于校准色（用于导出物理画布的强断言）。
 * 返回 { ok, checked, firstBad }。
 */
export function assertCalibrationRectPixels(canvas, rect) {
  const ctx = canvas.getContext('2d');
  const image = ctx.getImageData(rect.x, rect.y, rect.w, rect.h).data;
  const target = CALIBRATION_COLOR;
  let checked = 0;
  for (let y = 0; y < rect.h; y += 1) {
    for (let x = 0; x < rect.w; x += 1) {
      const i = (y * rect.w + x) * 4;
      checked += 1;
      if (image[i] !== target.r || image[i + 1] !== target.g ||
          image[i + 2] !== target.b || image[i + 3] !== 255) {
        return {
          ok: false,
          checked,
          firstBad: {
            x: rect.x + x, y: rect.y + y,
            actual: { r: image[i], g: image[i + 1], b: image[i + 2], a: image[i + 3] },
          },
        };
      }
    }
  }
  return { ok: true, checked };
}

/** 颜色距离（0 为完全一致），用于 dpr 非整数时屏幕底板采样的容差判断。 */
export function colorDistance(a, b = CALIBRATION_COLOR) {
  return Math.max(Math.abs(a.r - b.r), Math.abs(a.g - b.g), Math.abs(a.b - b.b));
}
