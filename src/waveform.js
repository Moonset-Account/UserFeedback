/**
 * 波形视图核心模块（无第三方依赖，浏览器与 Node 均可加载）。
 *
 * 题面关键约束：
 *  - 视图宽 96 像素，即 96 个像素列；每个像素列内有 N 个采样点（32 / 45 …）。
 *  - 极窄的反向脉冲（可能只有 1 个采样点）在滚动后仍必须可见：
 *    不能逐采样画点，必须按列聚合 min/max，把整列的极值范围画成一根连续竖条。
 *  - 每列最上、最下的着色像素必须与该列原始采样的 max/min 经同一映射后的行一致。
 *  - 同一列无论多少采样，都不得增加画布绘制调用数：每列最多 2 次 fillRect
 *    （跨零列按正/反极性分两段着色），整视图最多 96 * 2 = 192 次绘制。
 *  - 对照的旧实现逐采样 fillRect：96 * 32 = 3072 次，且 96 * 45 = 4320 次。
 */

export const VIEW_WIDTH = 96; // 波形视图宽度（CSS / 画布逻辑像素），同时是像素列数
export const VIEW_HEIGHT = 72; // 视图高度（题面未限定，取合成验证用的固定逻辑高度）
export const MAX_DRAW_CALLS = VIEW_WIDTH * 2; // 192：每列最多正/反两段

/** 固定量程：合成信号归一化在 [-1, 1] 附近；端点值映射到首/末行。 */
export const DEFAULT_DOMAIN = [-1, 1];
export const DEFAULT_BASELINE = 0;

/** 着色颜色（与 pixel 核验中的 RGB 比对一致，均为不透明十六进制）。 */
export const COLORS = {
  forward: '#38bdf8', // 正向波形 / 正向脉冲：天蓝
  reverse: '#f43f5e', // 反向脉冲：玫红
  neutral: '#94a3b8', // 辅助色（预留）
};

/** 画布上属于“绘制调用”的方法（路径构建不算绘制）。 */
export const PAINT_METHODS = [
  'fillRect',
  'strokeRect',
  'fill',
  'stroke',
  'drawImage',
];

/**
 * 确定性伪随机数（mulberry32），保证合成输入可复现、测试不依赖 Math.random。
 * @param {number} seed
 * @returns {() => number}
 */
export function mulberry32(seed) {
  let a = seed >>> 0;
  return function next() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function hexToRgb(hex) {
  const m = /^#?([0-9a-f]{6})$/i.exec(String(hex).trim());
  if (!m) throw new Error(`无法解析颜色: ${hex}`);
  const n = parseInt(m[1], 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255, 255];
}

/**
 * 数据值 -> 画布行号（y=0 在顶部）。纯函数，渲染器与测试预言共用。
 * 映射把 domain 的 lo 放到最后一行 H-1、hi 放到第 0 行，结果四舍五入并夹紧。
 * @param {number} value
 * @param {[number, number]} domain [lo, hi]
 * @param {number} height
 * @returns {number}
 */
export function valueToRow(value, domain = DEFAULT_DOMAIN, height = VIEW_HEIGHT) {
  const [lo, hi] = domain;
  if (!Number.isFinite(value)) throw new Error(`非法采样值: ${value}`);
  if (hi === lo) return Math.floor((height - 1) / 2); // 量程退化（全平量程）的保护
  const t = (value - lo) / (hi - lo); // 0 => lo（底部），1 => hi（顶部）
  const y = (1 - t) * (height - 1);
  return Math.max(0, Math.min(height - 1, Math.round(y)));
}

/**
 * 按像素列聚合采样。列 c 的半开区间为
 *   [windowStart + c*samplesPerColumn, windowStart + (c+1)*samplesPerColumn)
 * 滚动即改变 windowStart；区间越界的列标记 empty（不编造像素）。
 *
 * @param {{samples: ArrayLike<number>, samplesPerColumn: number, windowStart?: number}} model
 * @param {number} columnCount
 * @returns {Array<{x:number,start:number,end:number,count:number,min:number,max:number,minIndex:number,maxIndex:number,empty:boolean}>}
 */
export function computeColumns(model, columnCount = VIEW_WIDTH) {
  const samples = model.samples;
  const ppc = model.samplesPerColumn;
  const windowStart = model.windowStart ?? 0;
  if (!Number.isInteger(ppc) || ppc <= 0) throw new Error('samplesPerColumn 必须是正整数');

  /** @type {ReturnType<typeof computeColumns>} */
  const columns = [];
  for (let c = 0; c < columnCount; c += 1) {
    const start = windowStart + c * ppc;
    const end = start + ppc;
    let min = Infinity;
    let max = -Infinity;
    let minIndex = -1;
    let maxIndex = -1;
    let count = 0;
    const upper = Math.min(end, samples.length);
    for (let i = start; i < upper; i += 1) {
      const v = samples[i];
      if (!Number.isFinite(v)) continue; // 合成输入中不会出现；遇到脏数据也不污染极值
      count += 1;
      if (v < min) { min = v; minIndex = i; }
      if (v > max) { max = v; maxIndex = i; }
    }
    if (count === 0) {
      columns.push({ x: c, start, end, count: 0, min: NaN, max: NaN, minIndex: -1, maxIndex: -1, empty: true });
    } else {
      columns.push({ x: c, start, end, count, min, max, minIndex, maxIndex, empty: false });
    }
  }
  return columns;
}

/**
 * 批量渲染（修复后实现）：每列只画 1~2 个整数像素矩形。
 *  - 列内采样全部在基线上方：1 次正向色矩形，覆盖 [row(max), row(min)]；
 *  - 全部在基线下方：1 次反向色矩形；
 *  - 跨基线：上半段正向、下半段反向，共 2 次。
 * 矩形高度取 yBottom - yTop + 1，因此实际覆盖的最上/最下设备行
 * 恰好等于 valueToRow(max/min)，与原数据严格一致（1x、单位变换下无抗锯齿偏差）。
 *
 * @param {CanvasRenderingContext2D|any} ctx
 * @param {object} model
 * @param {object} [opts]
 * @returns {{drawCalls:number, columns:Array<object>}}
 */
export function renderWaveform(ctx, model, opts = {}) {
  const width = opts.width ?? VIEW_WIDTH;
  const height = opts.height ?? VIEW_HEIGHT;
  const domain = opts.domain ?? model.domain ?? DEFAULT_DOMAIN;
  const baseline = opts.baseline ?? model.baseline ?? DEFAULT_BASELINE;
  const colors = { ...COLORS, ...(opts.colors ?? {}) };
  const columns = computeColumns(model, width);

  let drawCalls = 0;
  const rendered = [];

  for (const col of columns) {
    if (col.empty) {
      rendered.push({ ...col, yMax: null, yMin: null, segments: [] });
      continue;
    }
    const yMax = valueToRow(col.max, domain, height); // 列内最大值 -> 最上行为
    const yMin = valueToRow(col.min, domain, height); // 列内最小值 -> 最下行为
    /** @type {Array<{color:string,yTop:number,yBottom:number}>} */
    const segments = [];

    if (col.max > baseline && col.min < baseline) {
      // 跨零列：正/反两段，各一次 fillRect（该列合计 2 次绘制）
      const yZero = valueToRow(baseline, domain, height);
      ctx.fillStyle = colors.forward;
      ctx.fillRect(col.x, yMax, 1, yZero - yMax + 1);
      drawCalls += 1;
      segments.push({ color: colors.forward, yTop: yMax, yBottom: yZero });

      ctx.fillStyle = colors.reverse;
      ctx.fillRect(col.x, yZero, 1, yMin - yZero + 1);
      drawCalls += 1;
      segments.push({ color: colors.reverse, yTop: yZero, yBottom: yMin });
    } else if (col.min >= baseline) {
      // 整列位于基线及以上：一次绘制
      ctx.fillStyle = colors.forward;
      ctx.fillRect(col.x, yMax, 1, yMin - yMax + 1);
      drawCalls += 1;
      segments.push({ color: colors.forward, yTop: yMax, yBottom: yMin });
    } else {
      // 整列位于基线及以下（含整列都是反向脉冲）：一次绘制，极值完整保留
      ctx.fillStyle = colors.reverse;
      ctx.fillRect(col.x, yMax, 1, yMin - yMax + 1);
      drawCalls += 1;
      segments.push({ color: colors.reverse, yTop: yMax, yBottom: yMin });
    }

    rendered.push({ ...col, yMax, yMin, segments });
  }

  return { drawCalls, columns: rendered };
}

/**
 * 旧实现（回归对照基线）：每个采样点单独一次 fillRect。
 * 峰谷位置同样正确（因为每个极值点都会被画到对应行），但绘制调用数 = 窗口内采样总数：
 * 32 点/列时 96*32 = 3072；45 点/列时 96*45 = 4320。
 * 仅用于测试与演示对照，不是推荐实现。
 */
export function renderPerSample(ctx, model, opts = {}) {
  const height = opts.height ?? VIEW_HEIGHT;
  const domain = opts.domain ?? model.domain ?? DEFAULT_DOMAIN;
  const baseline = opts.baseline ?? model.baseline ?? DEFAULT_BASELINE;
  const colors = { ...COLORS, ...(opts.colors ?? {}) };
  const columns = computeColumns(model, opts.width ?? VIEW_WIDTH);

  let drawCalls = 0;
  for (const col of columns) {
    if (col.empty) continue;
    for (let i = col.start; i < col.end && i < model.samples.length; i += 1) {
      const v = model.samples[i];
      if (!Number.isFinite(v)) continue;
      const y = valueToRow(v, domain, height);
      ctx.fillStyle = v < baseline ? colors.reverse : colors.forward;
      ctx.fillRect(col.x, y, 1, 1); // 一个采样一次绘制
      drawCalls += 1;
    }
  }
  return { drawCalls, columns };
}

/** 读取画布上某像素的 RGBA（真实 Canvas2D 与测试 mock 均需支持 getImageData）。 */
export function readPixelRGBA(ctx, x, y) {
  const d = ctx.getImageData(x, y, 1, 1).data;
  return [d[0], d[1], d[2], d[3]];
}

/**
 * 像素级核验：扫描每一列实际着色（alpha>0）的最上/最下像素行，
 * 与 computeColumns + valueToRow 得到的期望行逐一比对。
 * 这是题面“每列最上和最下的着色像素都要与原数据一致”的直接验证。
 *
 * @param {HTMLCanvasElement|{getContext:function}|CanvasRenderingContext2D} canvasOrCtx
 */
export function auditPaintedPixels(canvasOrCtx, model, opts = {}) {
  const ctx = typeof canvasOrCtx.getContext === 'function'
    ? canvasOrCtx.getContext('2d', { willReadFrequently: true })
    : canvasOrCtx;
  const width = opts.width ?? canvasOrCtx.width ?? VIEW_WIDTH;
  const height = opts.height ?? canvasOrCtx.height ?? VIEW_HEIGHT;
  const domain = opts.domain ?? model.domain ?? DEFAULT_DOMAIN;

  const image = ctx.getImageData(0, 0, width, height).data;
  const columns = computeColumns(model, width);
  /** @type {Array<object>} */
  const perColumn = [];
  /** @type {Array<object>} */
  const mismatches = [];

  for (const col of columns) {
    let actualTop = null;
    let actualBottom = null;
    for (let y = 0; y < height; y += 1) {
      const alpha = image[(y * width + col.x) * 4 + 3];
      if (alpha > 0) {
        if (actualTop === null) actualTop = y;
        actualBottom = y;
      }
    }

    if (col.empty) {
      const ok = actualTop === null;
      perColumn.push({ x: col.x, expectedTop: null, expectedBottom: null, actualTop, actualBottom, ok });
      if (!ok) mismatches.push({ x: col.x, kind: 'empty-column-painted', actualTop, actualBottom });
      continue;
    }

    const expectedTop = valueToRow(col.max, domain, height);
    const expectedBottom = valueToRow(col.min, domain, height);
    const ok = actualTop === expectedTop && actualBottom === expectedBottom;
    perColumn.push({ x: col.x, expectedTop, expectedBottom, actualTop, actualBottom, ok });
    if (!ok) {
      mismatches.push({ x: col.x, expectedTop, actualTop, expectedBottom, actualBottom });
    }
  }

  return { ok: mismatches.length === 0, mismatches, perColumn, width, height };
}

/**
 * 在真实/mock 2D 上下文上安装绘制调用计数器（按实例包装，不修改原型）。
 * 返回 counts 与 paintCalls()（只统计真正上屏的绘制方法），reset() 清零。
 */
export function createCallSpy(ctx) {
  /** @type {Record<string, number>} */
  const counts = {};
  const originals = {};
  const allMethods = [...new Set([...PAINT_METHODS, 'clearRect', 'beginPath', 'moveTo', 'lineTo', 'closePath', 'save', 'restore', 'setTransform'])];
  for (const method of allMethods) {
    if (typeof ctx[method] !== 'function') continue;
    counts[method] = 0;
    originals[method] = ctx[method].bind(ctx);
    ctx[method] = function spied(...args) {
      counts[method] += 1;
      return originals[method](...args);
    };
  }
  return {
    counts,
    reset() { for (const k of Object.keys(counts)) counts[k] = 0; },
    paintCalls() {
      return PAINT_METHODS.reduce((sum, m) => sum + (counts[m] ?? 0), 0);
    },
    restore() {
      for (const m of Object.keys(originals)) ctx[m] = originals[m];
    },
  };
}
