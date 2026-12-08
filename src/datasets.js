// 题面场景的数据构造：
//  - 32 栏样本：每栏上下两个部分交叠的多边形热区；
//  - 上层热区底部带一个透明缺口（凹轮廓，单环即可精确命中），
//    缺口位于上下层交叠带内，缺口处鼠标应穿透到下层；
//  - 45 栏变体：栏数扩大，并采用另一套确定性缺口位置模式（改变缺口位置）。
//
// 所有坐标都在固定的 1800x900 设计坐标系内；渲染与命中共用同一套数据。
// 几何约束（对全部确定性抖动取界后仍成立）：
//  - 每栏所有顶点严格落在自己的栏槽位单元格内（距单元格边界 >= 2px），
//    因此引擎按 x 做 O(1) 栏路由对“包含判定”是精确的；
//  - 缺口区间被钳制在底边两个唇角之间，唇长 >= lip，缺口壁探针不会穿出缺口。
//
// 每个上层热区同时提供两种等价几何描述：
//   zone.ring   —— 带缺口的单一凹轮廓（优化引擎与画布描边使用）；
//   zone.shape  —— 完整外轮廓 outer + 透明缺口 cutouts（独立 oracle / 等价性校验使用）。

import { mulberry32, ringBounds } from './geometry.js';

export const DESIGN = Object.freeze({ W: 1800, H: 900, marginX: 44 });

// 纵向布局（设计 px）。交叠带为 [Y_L_TOP 附近, Y_U_BOTTOM]。
const Y_U_TOP = 118; // 上层顶边
const Y_U_BOTTOM = 566; // 上层底边（缺口开口所在直线）
const Y_L_TOP = 428; // 下层顶边（左右略有斜度）
const Y_L_BOTTOM = 800; // 下层底边

// 栏几何距栏槽位单元格左右边界的最小内缩（配合各顶点抖动幅度，净余量 >= 2px）。
const SIDE_PAD = 7;
// 轮廓边界内外探针距离（px，远大于 1e-6 边界容差；对 45 栏窄缺口仍小于缺口半宽）。
export const EDGE_PROBE_OFFSET = 2.5;

export const DATASET_KEYS = Object.freeze(['sample32', 'wide45']);

const CONFIGS = {
  sample32: {
    key: 'sample32',
    label: '32 栏样本',
    columns: 32,
    seed: 0x32c0_1209, // 固定合成种子
    gapPattern: 'A',
  },
  wide45: {
    key: 'wide45',
    label: '45 栏 · 缺口移位',
    columns: 45,
    seed: 0x45c0_4954,
    gapPattern: 'B',
  },
};

export function getConfig(key) {
  const cfg = CONFIGS[key];
  if (!cfg) throw new Error(`未知数据集: ${key}`);
  return cfg;
}

/**
 * 缺口水平位置（相对栏中心的偏移比例，乘栏宽）。
 * 模式 A：32 栏样本，5 档循环、步长 0.07；
 * 模式 B：45 栏变体，7 档循环、步长 0.075、不同相位与乘数 —— 缺口位置整体改变。
 */
function gapOffsetFrac(pattern, i) {
  if (pattern === 'A') {
    const v = ((i * 7 + 3) % 5) - 2; // -2..2
    return v * 0.07;
  }
  const v = ((i * 11 + 5) % 7) - 3; // -3..3
  return v * 0.075;
}

function clamp(v, lo, hi) {
  return v < lo ? lo : v > hi ? hi : v;
}

function buildColumn(cfg, i) {
  const { W, marginX } = DESIGN;
  const N = cfg.columns;
  const pitch = (W - 2 * marginX) / N;
  const cellX = marginX + i * pitch;
  // 栏槽位内的基准左右边界（所有顶点的抖动都在其内侧预算内）
  const BL = cellX + SIDE_PAD;
  const BR = cellX + pitch - SIDE_PAD;
  const cc = (BL + BR) / 2;
  const colW = BR - BL;

  const rng = mulberry32(cfg.seed + i * 0x9e3779b1 + (cfg.gapPattern === 'A' ? 0x11 : 0x22));
  const j = (amp) => (rng() * 2 - 1) * amp;

  // ---- 先确定底边两个唇角（y 严格等于 Y_U_BOTTOM，保证外轮廓底边水平一致）----
  const v3x = BR - 2 + j(1); // 上层右下角（缺口右唇外端）
  const v8x = BL + 2 + j(1); // 上层左下角（缺口左唇外端）

  // ---- 缺口参数：期望位置/宽度，再钳制进安全口区间 [v8x+lip, v3x-lip] ----
  const lip = clamp(colW * 0.18, 3.2, 6); // 每侧底唇最小长度
  const mouthLo = v8x + lip;
  const mouthHi = v3x - lip;
  const offsetFrac = gapOffsetFrac(cfg.gapPattern, i);
  const desiredCenter = cc + offsetFrac * colW;
  const widthFrac = cfg.gapPattern === 'A' ? 0.34 + rng() * 0.1 : 0.34 + rng() * 0.1;
  const desiredWidth = colW * widthFrac;
  const gw = Math.min(desiredWidth, (mouthHi - mouthLo) * 0.92);
  const gapCenter = clamp(desiredCenter, mouthLo + gw / 2, mouthHi - gw / 2);
  const gapL = gapCenter - gw / 2;
  const gapR = gapCenter + gw / 2;

  const depth = cfg.gapPattern === 'A' ? 66 + rng() * 16 : 60 + rng() * 28;
  const ceilY = Y_U_BOTTOM - depth + j(2);
  const insetL = gw * (0.14 + rng() * 0.05);
  const insetR = gw * (0.14 + rng() * 0.05);
  const asym = cfg.gapPattern === 'B' ? j(gw * 0.08) : 0;

  // 缺口内壁两个顶点（天花板近似水平，B 模式带轻微不对称错位）
  const notchInnerR = [gapR - insetR + asym, ceilY];
  const notchInnerL = [gapL + insetL + asym, ceilY];
  const mouthR = [gapR, Y_U_BOTTOM];
  const mouthL = [gapL, Y_U_BOTTOM];

  // ---- 上层凹轮廓（屏幕坐标下顺时针绕向，缺口是底边向内咬出的梯形）----
  const upperRing = [
    [BL + 5 + j(2), Y_U_TOP + j(1.5)], // 0 左上
    [BR - 5 + j(2), Y_U_TOP + 5 + j(1.5)], // 1 右上（微斜）
    [BR + 2 + j(2), Y_U_BOTTOM - 34 + j(3)], // 2 右侧外扩（最右 <= BR+4 = 单元格右界-3）
    [v3x, Y_U_BOTTOM], // 3 右下角
    mouthR, // 4 缺口右口
    notchInnerR, // 5 缺口右内壁
    notchInnerL, // 6 缺口左内壁
    mouthL, // 7 缺口左口
    [v8x, Y_U_BOTTOM], // 8 左下角
    [BL - 2 + j(2), Y_U_TOP + 46 + j(3)], // 9 左侧（最左 >= BL-4 = 单元格左界+3）
  ];

  // 等价的“无缺口完整外轮廓”：用 3 -> 8 的水平底边替代缺口绕行链
  const upperOuter = [
    upperRing[0],
    upperRing[1],
    upperRing[2],
    upperRing[3],
    upperRing[8],
    upperRing[9],
  ];
  // 透明缺口区域（梯形），闭合边为底边上的开口段 mouthL -> mouthR
  const gapRing = [mouthL, mouthR, notchInnerR, notchInnerL];

  // ---- 下层多边形（六边形，顶边斜切，整体位于缺口下方并覆盖交叠带）----
  const lowerRing = [
    [BL - 2 + j(2), Y_L_TOP + 26 + j(3)], // 0 左上（顶边左低右高；最左 >= 单元格左界+3）
    [BR + 2 + j(2), Y_L_TOP + j(3)], // 1 右上（最右 <= 单元格右界-3）
    [BR + 3 + j(2), Y_L_BOTTOM - 26 + j(3)], // 2 右腰（最右 <= BR+5 = 单元格右界-2）
    [BR - 3 + j(1), Y_L_BOTTOM + j(1.5)], // 3 右下
    [BL + 3 + j(1), Y_L_BOTTOM + 5 + j(1.5)], // 4 左下
    [BL - 3 + j(2), Y_L_BOTTOM - 28 + j(3)], // 5 左腰（最左 >= BL-5 = 单元格左界+2）
  ];

  const columnNo = i + 1;
  // 选择较长的一条底唇，取唇段中点上方 20px 作为“交叠实心区”锚点
  // （该点位于上层轮廓内部、缺口壁之外，且落在下层覆盖带内）。
  const leftLipLen = gapL - v8x;
  const rightLipLen = v3x - gapR;
  const overlapAnchor = leftLipLen >= rightLipLen
    ? { x: (v8x + gapL) / 2, y: Y_U_BOTTOM - 20 }
    : { x: (v3x + gapR) / 2, y: Y_U_BOTTOM - 20 };
  // 编号规则（与叠放顺序无关的稳定序列号）：每栏下层为奇数 2c-1，上层为偶数 2c。
  // 悬停徽标、画布角标与测试断言全部使用该编号。
  const lower = {
    id: `c${String(columnNo).padStart(2, '0')}-lower`,
    no: columnNo * 2 - 1,
    column: columnNo,
    layer: 'lower',
    layerLabel: '下层',
    ring: lowerRing,
    bounds: ringBounds(lowerRing),
    shape: { outer: lowerRing, cutouts: [] },
    anchor: { x: cc, y: Y_L_BOTTOM - 70 },
  };
  const upper = {
    id: `c${String(columnNo).padStart(2, '0')}-upper`,
    no: columnNo * 2,
    column: columnNo,
    layer: 'upper',
    layerLabel: '上层 · 透明缺口',
    ring: upperRing,
    bounds: ringBounds(upperRing),
    shape: { outer: upperOuter, cutouts: [gapRing] },
    gap: {
      ring: gapRing,
      // 凹轮廓中构成缺口的三条边下标：4=右壁(口->内)，5=天花板，6=左壁(内->口)
      notchEdgeIndices: [4, 5, 6],
      center: { x: gapCenter, y: (Y_U_BOTTOM + ceilY) / 2 },
      mouth: { x: gapCenter, y: Y_U_BOTTOM },
      ceiling: { x: gapCenter, y: ceilY },
      offsetFrac,
      width: gw,
      depth: Y_U_BOTTOM - ceilY,
      pattern: cfg.gapPattern,
    },
    anchor: { x: cc, y: Y_U_TOP + 58 },
    overlapAnchor,
  };

  return { index: i, column: columnNo, pitch, cellX, BL, BR, colW, cc, upper, lower };
}

/** 构造一个完整数据集（32 或 45 栏）。结果确定性、可重复。 */
export function buildDataset(key) {
  const cfg = getConfig(key);
  const columns = [];
  const zones = [];
  for (let i = 0; i < cfg.columns; i += 1) {
    const col = buildColumn(cfg, i);
    columns.push(col);
    // zones 数组按叠放顺序排列：每栏先上层（最顶）后下层；栏间 x 不相交。
    zones.push(col.upper, col.lower);
  }
  return {
    key: cfg.key,
    label: cfg.label,
    columns: cfg.columns,
    seed: cfg.seed,
    gapPattern: cfg.gapPattern,
    layout: {
      W: DESIGN.W,
      H: DESIGN.H,
      marginX: DESIGN.marginX,
      pitch: (DESIGN.W - 2 * DESIGN.marginX) / cfg.columns,
    },
    y: { Y_U_TOP, Y_U_BOTTOM, Y_L_TOP, Y_L_BOTTOM },
    columns,
    zones,
  };
}

/** 按设计坐标 x 返回所属栏下标；落在两侧留白区返回 -1。 */
export function columnIndexAtX(ds, x) {
  const { marginX, pitch } = ds.layout;
  if (x < marginX - 1e-9 || x >= DESIGN.W - marginX + 1e-9) return -1;
  const idx = Math.floor((x - marginX) / pitch);
  return Math.min(Math.max(idx, 0), ds.columns - 1);
}
