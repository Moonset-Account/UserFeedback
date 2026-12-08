// 软件帧渲染器（Node 逻辑测试用）：用与 Canvas 渲染器完全相同的几何
// （geometry.js）把生成的 RGBA 纹理缓冲 blit 到 256×128 预览缓冲。
// 审计采样进度 p=k/8 时所有目标 x 都是 16px 的整数倍，因此这里是
// 确定性的整数像素拷贝；浏览器端的权威“实际颜色”核验由 Chrome 中
// 真实 Canvas 2D + getImageData 完成（见 tests/browser-tests.html）。

import {
  TEXTURE_SIZE,
  PREVIEW_WIDTH,
  PREVIEW_HEIGHT,
  PREVIEW_BACKDROP,
} from './config.js';
import { stepNeighborhood, textureCanvasX, isTextureOffscreen } from './geometry.js';

export function createPreviewBuffer() {
  const data = new Uint8ClampedArray(PREVIEW_WIDTH * PREVIEW_HEIGHT * 4);
  for (let p = 0; p < PREVIEW_WIDTH * PREVIEW_HEIGHT; p += 1) {
    const i = p * 4;
    data[i] = PREVIEW_BACKDROP[0];
    data[i + 1] = PREVIEW_BACKDROP[1];
    data[i + 2] = PREVIEW_BACKDROP[2];
    data[i + 3] = 255;
  }
  return { width: PREVIEW_WIDTH, height: PREVIEW_HEIGHT, data };
}

// 把一张 128×128 不透明纹理按整数左上角 (dx, dy=0) 拷贝进预览缓冲（带裁剪）。
function blitTexture(dst, src, dx) {
  const x0 = Math.max(0, dx | 0);
  const x1 = Math.min(PREVIEW_WIDTH, (dx | 0) + TEXTURE_SIZE);
  const sx0 = x0 - (dx | 0);
  const w = x1 - x0;
  if (w <= 0) return;
  for (let y = 0; y < TEXTURE_SIZE; y += 1) {
    const dstRow = y * PREVIEW_WIDTH * 4;
    const srcRow = y * TEXTURE_SIZE * 4;
    for (let x = 0; x < w; x += 1) {
      const si = srcRow + (sx0 + x) * 4;
      const di = dstRow + (x0 + x) * 4;
      // 产品纹理为不透明 RGBA（基色底 A=255），直接覆盖；
      // 若源带 alpha 则走 source-over，保持与 Canvas drawImage 同语义。
      const sa = src.data[si + 3] / 255;
      if (sa >= 1) {
        dst.data[di] = src.data[si];
        dst.data[di + 1] = src.data[si + 1];
        dst.data[di + 2] = src.data[si + 2];
        dst.data[di + 3] = 255;
      } else {
        const da = dst.data[di + 3] / 255;
        const outA = sa + da * (1 - sa);
        if (outA > 0) {
          dst.data[di] = (src.data[si] * sa + dst.data[di] * da * (1 - sa)) / outA;
          dst.data[di + 1] = (src.data[si + 1] * sa + dst.data[di + 1] * da * (1 - sa)) / outA;
          dst.data[di + 2] = (src.data[si + 2] * sa + dst.data[di + 2] * da * (1 - sa)) / outA;
          dst.data[di + 3] = outA * 255;
        }
      }
    }
  }
}

// 渲染某一步在进度 p 的一帧，返回新的预览 RGBA 缓冲（可直接喂给 decodeImageData）。
export function renderStepFrameBuffer(textureBuffers, from, dir, p) {
  const frame = createPreviewBuffer();
  for (const slot of stepNeighborhood(from, dir)) {
    const x = textureCanvasX(slot.layoutIndex, from, dir, p);
    if (isTextureOffscreen(x)) continue;
    blitTexture(frame, textureBuffers[slot.textureId], x);
  }
  return frame;
}

export function renderRestBuffer(textureBuffers, pos) {
  return renderStepFrameBuffer(textureBuffers, pos, 1, 0);
}
