// src/renderer.js
// 把 NV12 原生帧渲染到 ImageData。正确渲染器严格逐像素走
// viewToSource -> readPixelYUV，保证每个屏幕像素取本帧对应的原始 Y/U/V；
// buggy 渲染器刻意保留旧缺陷（色度取错相邻块/整片 slab 邻侧颜色），
// 仅用于在页面上对比展示问题，不参与任何正确性测试的期望路径。

import { viewToSource, isPortrait } from './orientation.js';
import { readPixelYUV, uvOffset } from './nv12.js';

/**
 * BT.601 full-range YUV -> RGB（与合成数据的全范围字节一致，不做 studio swing）。
 */
export function yuvToRgb(y, u, v) {
  const c = y;
  const d = u - 128;
  const e = v - 128;
  const r = Math.round(c + 1.402 * e);
  const g = Math.round(c - 0.344136 * d - 0.714136 * e);
  const b = Math.round(c + 1.772 * d);
  return {
    r: Math.max(0, Math.min(255, r)),
    g: Math.max(0, Math.min(255, g)),
    b: Math.max(0, Math.min(255, b)),
  };
}

/**
 * 正确渲染：视图窗口内每个屏幕像素映射回本帧原生坐标后取数。
 *
 * @param {object} frame createSyntheticFrame 的产物
 * @param {string} orientation
 * @param {{x:number,y:number}} viewOrigin 视图左上角在原生帧中的位置
 * @param {ImageData} imageData 尺寸需为 viewW x viewH
 */
export function renderViewCorrect(frame, orientation, viewOrigin, imageData) {
  const viewW = isPortrait(orientation) ? 24 : 36;
  const viewH = isPortrait(orientation) ? 36 : 24;
  if (imageData.width !== viewW || imageData.height !== viewH) {
    throw new Error(`ImageData 尺寸 ${imageData.width}x${imageData.height} 与视图 ${viewW}x${viewH} 不符`);
  }
  const data = imageData.data;
  for (let vy = 0; vy < viewH; vy++) {
    for (let vx = 0; vx < viewW; vx++) {
      const src = viewToSource({ x: vx, y: vy }, orientation, viewW, viewH);
      const fx = src.x + viewOrigin.x;
      const fy = src.y + viewOrigin.y;
      const idx = (vy * viewW + vx) * 4;
      if (fx < 0 || fy < 0 || fx >= frame.width || fy >= frame.height) {
        // 视图窗口超出帧边缘：屏幕像素标记为透明灰，而不是借用别处数据
        data[idx] = 32; data[idx + 1] = 32; data[idx + 2] = 32; data[idx + 3] = 255;
        continue;
      }
      const { y, u, v } = readPixelYUV(frame, fx, fy);
      const rgb = yuvToRgb(y, u, v);
      data[idx] = rgb.r;
      data[idx + 1] = rgb.g;
      data[idx + 2] = rgb.b;
      data[idx + 3] = 255;
    }
  }
  return imageData;
}

/**
 * 渲染单个原生矩形的放大标注（最近邻放大 scale 倍）。
 * 每个放大像素仍严格来自本帧 readPixelYUV，跨色度块边界也正确。
 */
export function renderZoomCorrect(frame, sourceRect, scale, imageData) {
  const { width: rw, height: rh } = sourceRect;
  if (imageData.width !== rw * scale || imageData.height !== rh * scale) {
    throw new Error('zoom ImageData 尺寸与矩形 x scale 不符');
  }
  const data = imageData.data;
  for (let sy = 0; sy < rh; sy++) {
    for (let sx = 0; sx < rw; sx++) {
      const { y, u, v } = readPixelYUV(frame, sourceRect.x + sx, sourceRect.y + sy);
      const rgb = yuvToRgb(y, u, v);
      for (let dy = 0; dy < scale; dy++) {
        for (let dx = 0; dx < scale; dx++) {
          const idx = ((sy * scale + dy) * rw * scale + (sx * scale + dx)) * 4;
          data[idx] = rgb.r;
          data[idx + 1] = rgb.g;
          data[idx + 2] = rgb.b;
          data[idx + 3] = 255;
        }
      }
    }
  }
  return imageData;
}

/**
 * 缺陷复现：旧代码在放大标注时，对奇数 x 起点的色度块归属处理错误，
 * 把“另一侧”（右侧相邻色度块）的 U/V 带进来。
 *
 * 具体错误：不做 floor(x/2)，而是用 (x+1)>>1（向上取整）选色度块，
 * 于是选框左边缘像素会显示右侧块的颜色。Y 仍取本帧正确亮度，
 * 与题面“边缘总带上另一侧的颜色”一致。
 */
export function renderZoomBuggyChroma(frame, sourceRect, scale, imageData) {
  const { width: rw, height: rh } = sourceRect;
  const data = imageData.data;
  for (let sy = 0; sy < rh; sy++) {
    for (let sx = 0; sx < rw; sx++) {
      const px = sourceRect.x + sx;
      const py = sourceRect.y + sy;
      const y = frame.data[py * frame.width + px];
      // 缺陷：色度块 x 向上取整（正确应为 px >> 1）
      const wrongCx = (px + 1) >> 1;
      const cy = py >> 1;
      const uv = uvOffset(Math.min(wrongCx, frame.width / 2 - 1), cy, frame.width, frame.height);
      const rgb = yuvToRgb(y, frame.data[uv], frame.data[uv + 1]);
      for (let dy = 0; dy < scale; dy++) {
        for (let dx = 0; dx < scale; dx++) {
          const idx = ((sy * scale + dy) * rw * scale + (sx * scale + dx)) * 4;
          data[idx] = rgb.r;
          data[idx + 1] = rgb.g;
          data[idx + 2] = rgb.b;
          data[idx + 3] = 255;
        }
      }
    }
  }
  return imageData;
}
