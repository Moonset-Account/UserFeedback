// js/geometry.js
// 标距层几何核心（同构：浏览器与 Node 测试共用，不依赖 DOM）。
//
// 图纸路径（模型单位，y 轴向下）：
//   起点 O = (0, 0)
//   拐角 C = (32, 0)   —— 向右 32 单位
//   终点 E = (32, 32)  —— 再向下 32 单位
//
// 横、纵放大倍率相互独立：
//   水平段屏幕长度 = 32 * scaleX（CSS px）
//   竖直段屏幕长度 = 32 * scaleY（CSS px）
//
// 标记要求“沿屏幕路径真正等距”：等距的度量是缩放后的屏幕弧长，
// 拐角两侧分别按各自放大后的段长参与计算，而不是按模型单位均分。

export const PATH_UNITS = Object.freeze({ horizontal: 32, vertical: 32 });

// SVG 画布为 700x520 的 CSS px 坐标（无 viewBox 缩放，1 用户单位 = 1 CSS px）。
export const DEFAULT_VIEW = Object.freeze({
  originX: 110,
  originY: 96,
  scaleX: 6,
  scaleY: 5,
});

// 拐角判定容差（CSS px）。生成的弧长误差在 1e-12 量级，1e-7 足够安全。
const CORNER_EPS = 1e-7;

// 既有“每个标记的几何采样”的工作量常数。
// 历史实现中该高密度邻域采样约占 4ms / 标记（同步执行）。
// 修复方案保留全部采样工作，只把它拆到多个主线程任务中执行（见 app.js 的
// 两级协作分块与 scheduler.js），而不是删掉采样。
// 该常数以目标浏览器（本机 HeadlessChrome 158）实测标定：6000 次迭代的干净
// 轮次约 4~8ms/标记（高 CPU 争用下耗时会波动，调度器按时间预算自适应）。
export const SAMPLE_ITERATIONS = 6000;
const SAMPLE_WINDOW_PX = 10; // 每个标记沿路径前后各 5px 的采样窗口

/**
 * 建立 L 形路径的屏幕几何描述。
 * @param {{originX?:number, originY?:number, scaleX:number, scaleY:number}} view
 * @param {{horizontal:number, vertical:number}} [units]
 */
export function createPath(view = DEFAULT_VIEW, units = PATH_UNITS) {
  const originX = Number(view.originX ?? DEFAULT_VIEW.originX);
  const originY = Number(view.originY ?? DEFAULT_VIEW.originY);
  const scaleX = Number(view.scaleX);
  const scaleY = Number(view.scaleY);
  if (!Number.isFinite(scaleX) || scaleX <= 0) {
    throw new RangeError('横向放大倍率 scaleX 必须是正数');
  }
  if (!Number.isFinite(scaleY) || scaleY <= 0) {
    throw new RangeError('纵向放大倍率 scaleY 必须是正数');
  }
  const unitsX = Number(units.horizontal);
  const unitsY = Number(units.vertical);
  if (!Number.isFinite(unitsX) || unitsX <= 0 || !Number.isFinite(unitsY) || unitsY <= 0) {
    throw new RangeError('路径单位长度必须是正数');
  }
  const horizontalLength = unitsX * scaleX; // 屏幕弧长（CSS px）
  const verticalLength = unitsY * scaleY;
  return Object.freeze({
    originX,
    originY,
    scaleX,
    scaleY,
    unitsX,
    unitsY,
    horizontalLength,
    verticalLength,
    cornerArc: horizontalLength, // 拐角在屏幕弧长坐标系中的位置
    totalLength: horizontalLength + verticalLength,
  });
}

/**
 * 按“沿屏幕路径的弧长 s（CSS px）”取路径上的点。
 * 拐角两侧使用各自缩放后的距离：水平段 x = originX + s；
 * 竖直段 x = originX + 32*scaleX，y = originY + (s - 32*scaleX)。
 */
export function pointAtArc(path, arc) {
  const s = Number(arc);
  if (!Number.isFinite(s)) throw new RangeError('弧长必须是有限数');
  const {
    originX, originY, scaleX, scaleY, unitsX, unitsY,
    horizontalLength: Lh, verticalLength: Lv, totalLength: L,
  } = path;

  if (s <= 0) {
    return {
      x: originX, y: originY, modelX: 0, modelY: 0,
      arc: 0, segment: 'start', atStart: true, atCorner: false, atEnd: false,
    };
  }
  if (s >= L) {
    return {
      x: originX + Lh, y: originY + Lv,
      modelX: unitsX, modelY: unitsY,
      arc: L, segment: 'end', atStart: false, atCorner: false, atEnd: true,
    };
  }
  if (s <= Lh - CORNER_EPS) {
    // 水平段：s 即放大后的横向屏幕距离
    const u = s / Lh; // 0..1
    return {
      x: originX + s,
      y: originY,
      modelX: u * unitsX,
      modelY: 0,
      arc: s,
      segment: 'horizontal',
      atStart: false, atCorner: false, atEnd: false,
    };
  }
  if (s >= Lh + CORNER_EPS) {
    // 竖直段：s - Lh 是拐角之后按纵向倍率放大的屏幕距离
    const local = s - Lh;
    const u = local / Lv; // 0..1
    return {
      x: originX + Lh,
      y: originY + local,
      modelX: unitsX,
      modelY: u * unitsY,
      arc: s,
      segment: 'vertical',
      atStart: false, atCorner: false, atEnd: false,
    };
  }
  // 恰好落在拐角（含浮点邻域）
  return {
    x: originX + Lh,
    y: originY,
    modelX: unitsX,
    modelY: 0,
    arc: Lh,
    segment: 'corner',
    atStart: false, atCorner: true, atEnd: false,
  };
}

/**
 * 标记刻度的解析方向角（SVG rotate 角度，度；屏幕坐标 y 向下）。
 * 水平段方向 0°（刻度竖直，与路径垂直）；竖直段方向 90°（刻度水平）；
 * 拐角处取两段方向的角平分线 45°，形成对角刻度。
 */
export function analyticTickAngleDeg(point) {
  if (point.segment === 'horizontal' || point.atStart) return 0;
  if (point.segment === 'vertical' || point.atEnd) return 90;
  return 45; // corner
}

/**
 * 规划 N 个含两端的等距标记。
 * @returns {{path:object, step:number, marks:Array<object>}}
 */
export function planMarks(count, view = DEFAULT_VIEW, units = PATH_UNITS) {
  const n = Number(count);
  if (!Number.isInteger(n) || n < 2) {
    throw new RangeError('标记数量必须是不小于 2 的整数（图纸必须包含两端）');
  }
  const path = createPath(view, units);
  const step = path.totalLength / (n - 1); // 相邻标记的屏幕弧长间距
  const marks = new Array(n);
  for (let i = 0; i < n; i += 1) {
    // 两端强制锚定到精确端点，避免累计浮点误差；内部用 i*step。
    const arc = i === 0 ? 0 : i === n - 1 ? path.totalLength : i * step;
    const p = pointAtArc(path, arc);
    marks[i] = {
      index: i,
      arc: p.arc,
      spacing: step,
      x: p.x,
      y: p.y,
      modelX: p.modelX,
      modelY: p.modelY,
      segment: p.segment,
      atStart: p.atStart,
      atCorner: p.atCorner,
      atEnd: p.atEnd,
      tickAngleDeg: analyticTickAngleDeg(p),
    };
  }
  return { path, step, marks };
}

/**
 * 既有几何采样的可分批状态机。
 *
 * 对标记邻域沿屏幕路径做高密度弧长采样，逐点进行法线/刻度剖面运算，
 * 累加局部切线方向与校验和。历史实现中该采样约 4ms / 标记（同步执行）。
 *
 * 修复方案保留全部采样计算，但把迭代拆成小批次：渲染调度器在批次之间
 * 检查任务时间预算并让出主线程，从而即使单机负载较高、单标记采样变慢，
 * 也不会让一个主线程任务达到 50ms 长任务阈值。
 */
export function createMarkSampler(plan, path, iterations = SAMPLE_ITERATIONS) {
  const n = Math.max(1, Math.floor(Number(iterations)));
  const Lh = path.horizontalLength;
  const L = path.totalLength;

  const state = {
    plan,
    n,
    k: 0,
    tangentX: 0,
    tangentY: 0,
    centroidX: 0,
    centroidY: 0,
    checksum: 0,
  };

  /** 同步执行至多 batchCount 次迭代，返回已完成的迭代数。 */
  function runBatch(batchCount = 2000) {
    const target = Math.min(n, state.k + Math.max(1, Math.floor(Number(batchCount))));
    for (let k = state.k; k < target; k += 1) {
      // 在标记邻域内按弧长均匀取样（k/(n-1) 映射到 [-窗口半宽, +窗口半宽]）
      const u = (n === 1 ? 0 : k / (n - 1) - 0.5) * SAMPLE_WINDOW_PX;
      let s = plan.arc + u;
      if (s < 0) s = 0;
      else if (s > L) s = L;

      let x;
      let y;
      let theta; // 该采样点所在段的路径方向角（弧度，屏幕坐标系）
      if (s <= Lh) {
        x = path.originX + s;
        y = path.originY;
        theta = 0;
      } else {
        x = path.originX + Lh;
        y = path.originY + (s - Lh);
        theta = Math.PI / 2;
      }

      // 法线方向（与路径垂直）上的刻度剖面采样运算
      const nx = -Math.sin(theta);
      const ny = Math.cos(theta);
      const profile = Math.sin(k * 0.0173 + plan.index * 0.371);
      const px = x + nx * profile * 0.35;
      const py = y + ny * profile * 0.35;

      state.centroidX += px;
      state.centroidY += py;
      state.tangentX += Math.cos(theta);
      state.tangentY += Math.sin(theta);

      // 确定性整数校验和，保证采样结果被真实使用、无法被优化掉
      state.checksum = (state.checksum + Math.imul(k + 1, 0x9e3779b1) ^ Math.imul(Math.round(px * 64), 73856093)) | 0;
    }
    state.k = target;
    return state.k;
  }

  function finish() {
    const tangentLen = Math.hypot(state.tangentX, state.tangentY) || 1;
    const sampledTangentDeg = (Math.atan2(state.tangentY / tangentLen, state.tangentX / tangentLen) * 180) / Math.PI;
    return {
      sampleCount: n,
      checksum: state.checksum,
      sampledTangentDeg,
      centroid: { x: state.centroidX / n, y: state.centroidY / n },
      windowPx: SAMPLE_WINDOW_PX,
    };
  }

  return {
    state,
    runBatch,
    finish,
    get done() { return state.k >= n; },
    get progress() { return state.k / n; },
  };
}

/**
 * 一次性同步完成单个标记的既有几何采样（约 4ms 的同步负载模型）。
 * Node 测试与“旧版同步绘制”阳性对照使用；修复后的浏览器渲染走
 * createMarkSampler 的分批协作路径。
 *
 * @param {object} plan planMarks 产出的单个标记描述
 * @param {object} path createPath 产出的路径
 * @param {number} [iterations] 采样迭代数（默认 SAMPLE_ITERATIONS）
 */
export function sampleMarkGeometry(plan, path, iterations = SAMPLE_ITERATIONS) {
  const sampler = createMarkSampler(plan, path, iterations);
  sampler.runBatch(Number.MAX_SAFE_INTEGER); // 单个同步批次跑完
  return sampler.finish();
}

/**
 * 独立参考实现：直接按缩放段长做弧长均分（供测试交叉校验）。
 * 返回与 planMarks 同构的简洁位置数组。
 */
export function referenceMarkPositions(count, view = DEFAULT_VIEW) {
  const sx = Number(view.scaleX);
  const sy = Number(view.scaleY);
  const ox = Number(view.originX ?? DEFAULT_VIEW.originX);
  const oy = Number(view.originY ?? DEFAULT_VIEW.originY);
  const Lh = PATH_UNITS.horizontal * sx;
  const Lv = PATH_UNITS.vertical * sy;
  const L = Lh + Lv;
  const n = Number(count);
  const d = L / (n - 1);
  return Array.from({ length: n }, (_, i) => {
    const s = i === 0 ? 0 : i === n - 1 ? L : i * d;
    if (s <= Lh) {
      return { x: ox + s, y: oy, arc: s, side: 'h' };
    }
    return { x: ox + Lh, y: oy + (s - Lh), arc: s, side: 'v' };
  });
}
