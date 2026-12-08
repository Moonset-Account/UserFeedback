/**
 * 256×256 合成画布场景：
 *  - 1 层不透明纸面底色；
 *  - 3 块不透明衬底面板（让半透明画层叠在不同底色上）；
 *  - 10 层半透明颜料画层（整数坐标轴对齐矩形，边缘均落在整数像素边界）。
 *
 * 同一套 LAYERS 定义用于：
 *  1. 浏览器中用 Canvas 2D fillRect 绘制真实画面（app.js）；
 *  2. Node/浏览器测试中用 software rasterizer 生成确定性 RGBA 缓冲作为参照画面；
 *  3. 内存 reader 模拟 getImageData，使核心取样逻辑可在无浏览器环境下完整测试。
 *
 * 所有采样坐标（fixtures.js）都特意横跨某条半透明画层的整数边缘，
 * 因此取样结果包含“边缘两侧”的真实混合色变化。
 */

export const SIZE = 256;

/** 不透明暖纸底色。 */
export const PAPER = Object.freeze({ r: 237, g: 233, b: 224, a: 255 });

/**
 * 绘制顺序即数组顺序。矩形覆盖像素列 [x, x+w)、行 [y, y+h)，
 * 与 Canvas fillRect 对整数参数的覆盖规则一致（整数边界无抗锯齿）。
 */
export const LAYERS = Object.freeze([
  {
    id: 'paper',
    name: '纸面底色（不透明）',
    x: 0, y: 0, w: SIZE, h: SIZE,
    color: { ...PAPER },
  },
  {
    id: 'panel-blue',
    name: '靛蓝衬板（不透明）',
    x: 10, y: 10, w: 104, h: 70,
    color: { r: 64, g: 96, b: 150, a: 255 },
  },
  {
    id: 'panel-orange',
    name: '赭橙衬板（不透明）',
    x: 150, y: 14, w: 96, h: 56,
    color: { r: 176, g: 110, b: 60, a: 255 },
  },
  {
    id: 'panel-teal',
    name: '青绿衬板（不透明）',
    x: 142, y: 196, w: 104, h: 50,
    color: { r: 40, g: 110, b: 104, a: 255 },
  },
  // ---- 半透明颜料画层（被取样的边缘层）----
  {
    id: 'P1-red',
    name: 'P1 朱红半透明层',
    x: 96, y: 30, w: 66, h: 40, // 边缘：左 x=96 / 右 x=162 / 上 y=30 / 下 y=70
    color: { r: 214, g: 64, b: 58, a: 120 },
  },
  {
    id: 'P2-green',
    name: 'P2 翠绿半透明层',
    x: 36, y: 84, w: 88, h: 38, // 左 36 / 右 124 / 上 84 / 下 122
    color: { r: 54, g: 168, b: 116, a: 110 },
  },
  {
    id: 'P3-violet',
    name: 'P3 紫罗兰半透明层',
    x: 148, y: 100, w: 66, h: 42, // 左 148 / 右 214 / 上 100 / 下 142
    color: { r: 122, g: 82, b: 200, a: 130 },
  },
  {
    id: 'P4-orange',
    name: 'P4 橙黄半透明层',
    x: 26, y: 158, w: 98, h: 38, // 左 26 / 右 124 / 上 158 / 下 196
    color: { r: 232, g: 158, b: 42, a: 140 },
  },
  {
    id: 'P5-teal',
    name: 'P5 青蓝半透明层',
    x: 138, y: 170, w: 74, h: 44, // 左 138 / 右 212 / 上 170 / 下 214
    color: { r: 38, g: 162, b: 182, a: 115 },
  },
  {
    id: 'P6-yellow',
    name: 'P6 明黄半透明层',
    x: 180, y: 34, w: 54, h: 66, // 左 180 / 右 234 / 上 34 / 下 100
    color: { r: 255, g: 202, b: 64, a: 105 },
  },
  {
    id: 'P7-magenta',
    name: 'P7 品红半透明层',
    x: 56, y: 206, w: 122, h: 36, // 左 56 / 右 178 / 上 206 / 下 242
    color: { r: 202, g: 62, b: 162, a: 125 },
  },
  {
    id: 'P8-blue',
    name: 'P8 靛蓝半透明层',
    x: 16, y: 192, w: 66, h: 32, // 左 16 / 右 82 / 上 192 / 下 224
    color: { r: 86, g: 92, b: 220, a: 120 },
  },
  {
    id: 'P9-lime',
    name: 'P9 青柠半透明层',
    x: 108, y: 120, w: 52, h: 30, // 左 108 / 右 160 / 上 120 / 下 150
    color: { r: 120, g: 200, b: 70, a: 100 },
  },
  {
    id: 'P10-sky',
    name: 'P10 天蓝半透明层',
    x: 60, y: 128, w: 48, h: 26, // 左 60 / 右 108 / 上 128 / 下 154
    color: { r: 70, g: 190, b: 220, a: 108 },
  },
]);

/**
 * 按 Canvas 2D source-over 规则做软件栅格化，返回长度 size*size*4 的
 * Uint8ClampedArray（RGBA，行优先）。采用四舍五入到 8 位通道。
 * 场景第一层为全幅不透明底色，因此所有像素最终 alpha=255。
 */
export function rasterizeScene(layers = LAYERS, size = SIZE) {
  const buffer = new Uint8ClampedArray(size * size * 4);
  for (const layer of layers) {
    const { x, y, w, h, color } = layer;
    const x0 = Math.max(0, x);
    const y0 = Math.max(0, y);
    const x1 = Math.min(size, x + w);
    const y1 = Math.min(size, y + h);
    const sa = color.a / 255;
    for (let py = y0; py < y1; py += 1) {
      for (let px = x0; px < x1; px += 1) {
        const p = (py * size + px) * 4;
        const dr = buffer[p];
        const dg = buffer[p + 1];
        const db = buffer[p + 2];
        const da = buffer[p + 3] / 255;
        const outA = sa + da * (1 - sa);
        const invOutA = outA === 0 ? 0 : 1 / outA;
        buffer[p] = Math.round((color.r * sa + dr * da * (1 - sa)) * invOutA);
        buffer[p + 1] = Math.round((color.g * sa + dg * da * (1 - sa)) * invOutA);
        buffer[p + 2] = Math.round((color.b * sa + db * da * (1 - sa)) * invOutA);
        buffer[p + 3] = Math.round(outA * 255);
      }
    }
  }
  return buffer;
}

/** 读取软件缓冲中某个像素的 RGBA（返回新数组，便于断言深比较）。 */
export function pixelAtBuffer(buffer, x, y, size = SIZE) {
  const p = (y * size + x) * 4;
  return [buffer[p], buffer[p + 1], buffer[p + 2], buffer[p + 3]];
}

/**
 * 用软件缓冲构造一个模拟 CanvasRenderingContext2D 的读取器：
 * getImageData(x,y,w,h) 返回与真实 API 同形的 { width, height, data }。
 * 测试中所有请求矩形都在画布内；越界部分按透明黑填充（与画布语义近似）。
 */
export function createBufferReader(buffer, size = SIZE) {
  return {
    getImageData(x, y, w, h) {
      if (!Number.isInteger(w) || !Number.isInteger(h) || w <= 0 || h <= 0) {
        throw new RangeError(`getImageData: 非法矩形尺寸 ${w}×${h}`);
      }
      const data = new Uint8ClampedArray(w * h * 4);
      for (let j = 0; j < h; j += 1) {
        for (let i = 0; i < w; i += 1) {
          const sx = x + i;
          const sy = y + j;
          if (sx >= 0 && sy >= 0 && sx < size && sy < size) {
            const sp = (sy * size + sx) * 4;
            const dp = (j * w + i) * 4;
            data[dp] = buffer[sp];
            data[dp + 1] = buffer[sp + 1];
            data[dp + 2] = buffer[sp + 2];
            data[dp + 3] = buffer[sp + 3];
          }
        }
      }
      return { width: w, height: h, data };
    },
  };
}

/** 在真实 Canvas 2D 上下文上绘制同一套合成场景（整数矩形，无外部资源）。 */
export function drawSceneToContext(ctx, layers = LAYERS) {
  ctx.clearRect(0, 0, SIZE, SIZE);
  for (const layer of layers) {
    const { color } = layer;
    ctx.fillStyle = `rgba(${color.r}, ${color.g}, ${color.b}, ${color.a / 255})`;
    ctx.fillRect(layer.x, layer.y, layer.w, layer.h);
  }
}

/** 列出某坐标命中的画层 id（调试/展示用）。 */
export function layersAtPoint(x, y, layers = LAYERS) {
  return layers
    .filter((l) => x >= l.x && x < l.x + l.w && y >= l.y && y < l.y + l.h)
    .map((l) => l.id);
}
