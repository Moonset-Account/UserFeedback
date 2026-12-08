// 渲染与像素核验工具。所有绘制先落在离屏画布，只有提交检查点才复制到
// 可见画布；提交次数即“绘制提交数”，用于核验每个可见区间最多一次。

/**
 * 优先使用真正的 OffscreenCanvas；不可用时回退到普通 canvas 元素，
 * 两者对本测试暴露的 2D 上下文接口一致。
 */
export function createOffscreenCanvas(width, height) {
  if (typeof OffscreenCanvas !== 'undefined') {
    return new OffscreenCanvas(width, height);
  }
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  return canvas;
}

/**
 * 把当前状态画到离屏画布：清屏 -> 底色 -> 运动方块（位置来自可见时间
 * 插值，颜色来自该显示帧合并后的最后一个状态更新）。
 */
export function renderFrame(ctx, width, height, pose, state) {
  ctx.fillStyle = '#0b1020';
  ctx.fillRect(0, 0, width, height);

  const size = state.size;
  const x = Math.round(pose.x);
  const y = Math.round(pose.y);
  ctx.fillStyle = state.color;
  ctx.fillRect(x, y, size, size);

  return { x, y, size, color: state.color };
}

/** 读取可见画布上某像素的 RGBA（用于最终像素核验） */
export function readPixel(canvas, x, y) {
  const ctx = canvas.getContext('2d');
  const d = ctx.getImageData(Math.round(x), Math.round(y), 1, 1).data;
  return { r: d[0], g: d[1], b: d[2], a: d[3] };
}

/** '#rrggbb' -> {r,g,b}，测试合成颜色均为该格式 */
export function hexToRgb(hex) {
  const m = /^#([0-9a-f]{6})$/i.exec(hex);
  if (!m) throw new Error(`bad hex color: ${hex}`);
  const n = parseInt(m[1], 16);
  return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255 };
}

/**
 * 对画布做轻量校验和：按固定网格采样像素。用于跨帧比较“同一显示帧
 * 之前到达的数十个更新只能呈现最后一个”。
 */
export function canvasChecksum(canvas, step = 8) {
  const ctx = canvas.getContext('2d');
  const { width, height } = canvas;
  const data = ctx.getImageData(0, 0, width, height).data;
  let h = 2166136261;
  for (let y = 0; y < height; y += step) {
    for (let x = 0; x < width; x += step) {
      const i = (y * width + x) * 4;
      for (let k = 0; k < 4; k++) {
        h ^= data[i + k];
        h = Math.imul(h, 16777619);
      }
    }
  }
  return h >>> 0;
}
