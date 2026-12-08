/**
 * Node 环境下的最小 Canvas2D mock：
 *  - 记录所有绘制调用（供调用数断言）；
 *  - 用整数光栅缓冲真实执行 fillRect 的像素覆盖，使 auditPaintedPixels
 *    的 getImageData 像素核验在 Node 中也能跑（与 Chrome 行为在整数矩形场景一致）。
 * 仅用于本地测试，不依赖任何 npm 包或网络。
 */

function parseColor(style) {
  if (typeof style !== 'string') return [0, 0, 0, 255];
  const hex = /^#([0-9a-f]{6})$/i.exec(style.trim());
  if (hex) {
    const n = parseInt(hex[1], 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255, 255];
  }
  if (style === 'transparent') return [0, 0, 0, 0];
  // 支持 rgb()/rgba()
  const rgb = /rgba?\(([^)]+)\)/.exec(style);
  if (rgb) {
    const parts = rgb[1].split(',').map((s) => Number(s.trim()));
    return [parts[0] | 0, parts[1] | 0, parts[2] | 0, parts.length === 4 ? Math.round(parts[3] * 255) : 255];
  }
  return [0, 0, 0, 255];
}

export function createMockCanvas(width = 96, height = 72) {
  const buffer = new Uint8ClampedArray(width * height * 4);

  const ctx = {
    canvas: null,
    width,
    height,
    fillStyle: '#000000',
    strokeStyle: '#000000',
    globalAlpha: 1,
    lineWidth: 1,
    _calls: [],
    _log(method, args) {
      this._calls.push({ method, args: Array.from(args), fillStyle: this.fillStyle });
    },
    _blendPixel(x, y, color) {
      if (x < 0 || y < 0 || x >= width || y >= height) return;
      const i = (y * width + x) * 4;
      const [r, g, b, a] = color;
      if (a === 255) {
        buffer[i] = r; buffer[i + 1] = g; buffer[i + 2] = b; buffer[i + 3] = 255;
      } else if (a > 0) {
        const sa = a / 255;
        const da = buffer[i + 3] / 255;
        const outA = sa + da * (1 - sa);
        buffer[i] = Math.round((r * sa + buffer[i] * da * (1 - sa)) / outA);
        buffer[i + 1] = Math.round((g * sa + buffer[i + 1] * da * (1 - sa)) / outA);
        buffer[i + 2] = Math.round((b * sa + buffer[i + 2] * da * (1 - sa)) / outA);
        buffer[i + 3] = Math.round(outA * 255);
      }
    },
    fillRect(x, y, w, h) {
      this._log('fillRect', [x, y, w, h]);
      const color = parseColor(this.fillStyle);
      const x0 = Math.max(0, Math.floor(x));
      const y0 = Math.max(0, Math.floor(y));
      const x1 = Math.min(width, Math.ceil(x + w));
      const y1 = Math.min(height, Math.ceil(y + h));
      for (let yy = y0; yy < y1; yy += 1) {
        for (let xx = x0; xx < x1; xx += 1) this._blendPixel(xx, yy, color);
      }
    },
    clearRect(x, y, w, h) {
      this._log('clearRect', [x, y, w, h]);
      const x0 = Math.max(0, Math.floor(x));
      const y0 = Math.max(0, Math.floor(y));
      const x1 = Math.min(width, Math.ceil(x + w));
      const y1 = Math.min(height, Math.ceil(y + h));
      for (let yy = y0; yy < y1; yy += 1) {
        for (let xx = x0; xx < x1; xx += 1) {
          const i = (yy * width + xx) * 4;
          buffer[i] = 0; buffer[i + 1] = 0; buffer[i + 2] = 0; buffer[i + 3] = 0;
        }
      }
    },
    strokeRect() { this._log('strokeRect', arguments); },
    fill() { this._log('fill', arguments); },
    stroke() { this._log('stroke', arguments); },
    drawImage() { this._log('drawImage', arguments); },
    beginPath() { this._log('beginPath', []); },
    moveTo() { this._log('moveTo', arguments); },
    lineTo() { this._log('lineTo', arguments); },
    closePath() { this._log('closePath', []); },
    save() { this._log('save', []); },
    restore() { this._log('restore', []); },
    setTransform() { this._log('setTransform', arguments); },
    getImageData(x = 0, y = 0, w = width, h = height) {
      const out = new Uint8ClampedArray(w * h * 4);
      for (let yy = 0; yy < h; yy += 1) {
        for (let xx = 0; xx < w; xx += 1) {
          const sx = x + xx;
          const sy = y + yy;
          if (sx < 0 || sy < 0 || sx >= width || sy >= height) continue;
          const si = (sy * width + sx) * 4;
          const di = (yy * w + xx) * 4;
          out[di] = buffer[si];
          out[di + 1] = buffer[si + 1];
          out[di + 2] = buffer[si + 2];
          out[di + 3] = buffer[si + 3];
        }
      }
      return { data: out, width: w, height: h };
    },
    putImageData() { this._log('putImageData', arguments); },
  };

  const canvas = {
    width,
    height,
    _buffer: buffer,
    getContext(type) {
      if (type !== '2d') throw new Error(`mock 仅支持 2d，收到 ${type}`);
      return ctx;
    },
  };
  ctx.canvas = canvas;
  return canvas;
}

/** 提供给 src/acceptance.js 的后端工厂。 */
export const nodeBackend = {
  createCanvas(width, height) {
    return createMockCanvas(width, height);
  },
};
