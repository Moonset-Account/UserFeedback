// 八张 128×128 RGBA 合成纹理的确定性生成器。
// 不使用任何外部图片/网络资源：所有像素由本模块的绘图原语算出。
// 每张纹理属于一个颜色家族（见 palette.js），并带有可按颜色回解的
// 身份编码块、中心活动圆环与活动波形条——对应题面中的“活动”纹理内容。

import { TEXTURE_SIZE, TEXTURE_COUNT } from './config.js';
import { FAMILIES } from './palette.js';

const clamp255 = (v) => (v < 0 ? 0 : v > 255 ? 255 : v | 0);

// 对 RGBA 缓冲做一次 source-over 混合（目标已有不透明底时结果 alpha 恒为 255）。
function blendPixel(data, i, r, g, b, a) {
  const sa = a / 255;
  const da = data[i + 3] / 255;
  const outA = sa + da * (1 - sa);
  if (outA <= 1e-6) {
    data[i] = clamp255(r);
    data[i + 1] = clamp255(g);
    data[i + 2] = clamp255(b);
    data[i + 3] = 0;
    return;
  }
  data[i] = clamp255((r * sa + data[i] * da * (1 - sa)) / outA);
  data[i + 1] = clamp255((g * sa + data[i + 1] * da * (1 - sa)) / outA);
  data[i + 2] = clamp255((b * sa + data[i + 2] * da * (1 - sa)) / outA);
  data[i + 3] = clamp255(outA * 255);
}

function fillRect(buf, x, y, w, h, color, alpha = 255) {
  const x0 = Math.max(0, x | 0);
  const y0 = Math.max(0, y | 0);
  const x1 = Math.min(buf.width, (x + w) | 0);
  const y1 = Math.min(buf.height, (y + h) | 0);
  const [r, g, b] = color;
  for (let yy = y0; yy < y1; yy += 1) {
    for (let xx = x0; xx < x1; xx += 1) {
      blendPixel(buf.data, (yy * buf.width + xx) * 4, r, g, b, alpha);
    }
  }
}

function fillCircle(buf, cx, cy, radius, color, alpha = 255) {
  const [r, g, b] = color;
  const x0 = Math.max(0, Math.floor(cx - radius));
  const x1 = Math.min(buf.width - 1, Math.ceil(cx + radius));
  const y0 = Math.max(0, Math.floor(cy - radius));
  const y1 = Math.min(buf.height - 1, Math.ceil(cy + radius));
  const rr = radius * radius;
  for (let yy = y0; yy <= y1; yy += 1) {
    for (let xx = x0; xx <= x1; xx += 1) {
      const dx = xx - cx;
      const dy = yy - cy;
      if (dx * dx + dy * dy <= rr) {
        blendPixel(buf.data, (yy * buf.width + xx) * 4, r, g, b, alpha);
      }
    }
  }
}

// 确定性伪随机（仅用于波形条高度，种子来自纹理编号，保证可复现）。
function hash01(n) {
  let x = Math.imul(n + 0x9e3779b9, 0x85ebca6b);
  x ^= x >>> 13;
  x = Math.imul(x, 0xc2b2ae35);
  x ^= x >>> 16;
  return (x >>> 0) / 4294967296;
}

export function createTextureBuffer(id) {
  if (id < 0 || id >= TEXTURE_COUNT) throw new Error(`texture id out of range: ${id}`);
  const S = TEXTURE_SIZE;
  const fam = FAMILIES[id];
  const buf = { width: S, height: S, data: new Uint8ClampedArray(S * S * 4) };

  // 1) 不透明家族基色底（RGBA，A=255）。
  fillRect(buf, 0, 0, S, S, fam.base, 255);

  // 2) 暗边边框：让每张纹理在预览中边界清晰，实际颜色可核。
  fillRect(buf, 0, 0, S, 6, fam.shade, 255);
  fillRect(buf, 0, S - 6, S, 6, fam.shade, 255);
  fillRect(buf, 0, 0, 6, S, fam.shade, 255);
  fillRect(buf, S - 6, 0, 6, S, fam.shade, 255);

  // 3) 身份编码：3 个二进制位块表示纹理编号（0..7），亮块=1，暗块=0。
  for (let bit = 0; bit < 3; bit += 1) {
    const on = (id >> bit) & 1;
    const x = 16 + bit * 20;
    fillRect(buf, x, 14, 12, 12, on ? fam.light : fam.shade, 255);
  }
  // 编号分隔细线
  fillRect(buf, 14, 32, 52, 2, fam.shade, 200);

  // 4) 中心活动圆环 + 核心亮点（活动解码的主要颜色证据）。
  fillCircle(buf, 64, 62, 36, fam.tint, 255);
  fillCircle(buf, 64, 62, 26, fam.base, 255);
  fillCircle(buf, 64, 62, 18, fam.shade, 235);
  fillCircle(buf, 64, 62, 9, fam.light, 255);

  // 5) 底部“活动波形”条：高度由编号确定性派生，半透明叠绘以真实走 RGBA 混合。
  const barCount = 8;
  const barW = 8;
  const gap = 4;
  const totalW = barCount * barW + (barCount - 1) * gap; // 92
  const startX = Math.round((S - totalW) / 2); // 18
  for (let b = 0; b < barCount; b += 1) {
    const h = 10 + Math.round(hash01(id * 31 + b * 7) * 26); // 10..36
    const x = startX + b * (barW + gap);
    const y = S - 18 - h;
    const color = b % 2 === 0 ? fam.tint : fam.light;
    fillRect(buf, x, y, barW, h, color, 215);
  }
  fillRect(buf, 14, S - 16, S - 28, 2, fam.shade, 220);

  return buf;
}

export function createTextureBuffers(count = TEXTURE_COUNT) {
  return Array.from({ length: count }, (_, id) => createTextureBuffer(id));
}

// 浏览器专用：把 RGBA 缓冲上传到 128×128 canvas，作为预览渲染的真实纹理源。
export function createTextureCanvases(options = {}) {
  const doc = options.document || (typeof document !== 'undefined' ? document : null);
  if (!doc) throw new Error('createTextureCanvases needs a DOM document');
  return createTextureBuffers().map((buf, id) => {
    const canvas = doc.createElement('canvas');
    canvas.width = TEXTURE_SIZE;
    canvas.height = TEXTURE_SIZE;
    const ctx = canvas.getContext('2d');
    const imageData = new ImageData(new Uint8ClampedArray(buf.data), TEXTURE_SIZE, TEXTURE_SIZE);
    ctx.putImageData(imageData, 0, 0);
    canvas.dataset.textureId = String(id);
    return canvas;
  });
}
