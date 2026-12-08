// 浏览器端预览渲染器：在 256×128 的真实 Canvas 后备上绘制两张 128×128
// RGBA 纹理；移动过渡按 geometry.js 的同一套几何逐帧绘制。
// 审计所需的“实际颜色”通过 getImageData 从这块画布回读，而不是来自模型状态。

import {
  TEXTURE_SIZE,
  PREVIEW_WIDTH,
  PREVIEW_HEIGHT,
  PREVIEW_BACKDROP,
  rgbaString,
} from './config.js';
import { stepNeighborhood, textureCanvasX, isTextureOffscreen, mod } from './geometry.js';

export class PreviewRenderer {
  constructor(canvas, textures, options = {}) {
    if (!canvas || !canvas.getContext) throw new Error('PreviewRenderer requires a canvas');
    this.canvas = canvas;
    this.canvas.width = PREVIEW_WIDTH;
    this.canvas.height = PREVIEW_HEIGHT;
    this.ctx = canvas.getContext('2d', { willReadFrequently: true });
    this.textures = textures; // 长度 8 的 canvas（或其它可 drawImage 源）
    this.backdrop = options.backdrop || PREVIEW_BACKDROP;
    // 所有绘制都是 1:1 整数对齐；关闭平滑，避免任何边缘重采样污染颜色核验。
    this.ctx.imageSmoothingEnabled = false;
  }

  paintBackdrop() {
    const { ctx } = this;
    ctx.fillStyle = rgbaString(this.backdrop, 1);
    ctx.fillRect(0, 0, PREVIEW_WIDTH, PREVIEW_HEIGHT);
  }

  drawSlot(slot, p, from, dir) {
    const x = textureCanvasX(slot.layoutIndex, from, dir, p);
    if (isTextureOffscreen(x)) return;
    const source = this.textures[slot.textureId];
    // x 在审计采样下为整数；四舍五入保证动画浮点进度下也不产生负坐标歧义。
    this.ctx.drawImage(source, Math.round(x), 0, TEXTURE_SIZE, TEXTURE_SIZE);
  }

  // 绘制“从 from 窗口沿 dir 移动一步、进度 p”的过渡帧。
  renderStepFrame(from, dir, p) {
    this.paintBackdrop();
    for (const slot of stepNeighborhood(from, dir)) {
      this.drawSlot(slot, p, from, dir);
    }
    return this.readPixels();
  }

  // 静止帧：窗口 pos 显示 [pos, pos+1]。
  renderRest(pos) {
    return this.renderStepFrame(mod(pos, this.textures.length), 1, 0);
  }

  readPixels() {
    return this.ctx.getImageData(0, 0, PREVIEW_WIDTH, PREVIEW_HEIGHT);
  }

  // 可视化滑动动画（仅用于界面播放；审计使用确定性的 renderStepFrame 采样）。
  animateStep(from, dir, options = {}) {
    const duration = options.duration ?? 220;
    const easing = options.easing || ((t) => (t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2));
    return new Promise((resolve) => {
      const start = (typeof performance !== 'undefined' ? performance.now() : Date.now());
      const tick = (now) => {
        const t = Math.min(1, (now - start) / duration);
        this.renderStepFrame(from, dir, easing(t));
        if (t < 1) {
          (typeof requestAnimationFrame !== 'undefined'
            ? requestAnimationFrame(tick)
            : setTimeout(() => tick(Date.now()), 16));
        } else {
          this.renderRest(mod(from + dir, this.textures.length));
          resolve();
        }
      };
      (typeof requestAnimationFrame !== 'undefined'
        ? requestAnimationFrame(tick)
        : setTimeout(() => tick(Date.now()), 16));
    });
  }
}
