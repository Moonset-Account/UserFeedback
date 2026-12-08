/**
 * 合成测试坐标（全部为确定性手工构造的 localhost 级合成输入，无随机、无外部数据）。
 *
 * 坐标设计与 src/scene.js 的画层边缘严格对齐：每条短带都是同一扫描行上
 * 一段连续相邻 x，且游程横跨某个半透明画层的整数边缘；带内至少有一个
 * 重复点击和一对相邻点。场景 A/B 的 16 条带使用互不相同的 y 行，
 * A 内各行最小间距 6px，B 为“错开”布局（行位与左右位置交错）。
 *
 * 所有数量都是显式可核对的：
 *   A：8 带 × 每带 4 次点击（含 1 个重复）= 32 坐标；
 *      每带去重后 3 个相邻列 -> 规划为 8 个 1×3 矩形 -> 8 次调用 / 24 像素面积。
 *   B：8 带点击数 6+5+5+6+5+6+6+6 = 45；
 *      去重游程宽度 5+4+4+5+4+5+5+5 = 37 -> 8 次调用 / 37 像素面积。
 */

function band(y, xs) {
  return xs.map((x) => ({ x, y }));
}

/** 场景 A：32 次点选，8 条互不相邻的短扫描带（自上而下按扫描行排列）。 */
export const SCENARIO_A = Object.freeze({
  id: 'A-32',
  title: '场景 A · 32 次点选 / 8 条短带',
  description:
    '32 个坐标分布在 8 条互不相邻的短扫描带，每带含重复点与相邻点，游程横跨半透明画层边缘。',
  coords: Object.freeze([
    ...band(48, [95, 96, 96, 97]), // A1 横跨 P1 左缘 x=96（95 衬板侧 / 96-97 画层侧）
    ...band(58, [179, 180, 180, 181]), // A2 横跨 P6 左缘 x=180（赭橙衬板上）
    ...band(104, [122, 123, 123, 124]), // A3 横跨 P2 右缘 x=124
    ...band(110, [147, 148, 148, 149]), // A4 横跨 P3 左缘 x=148
    ...band(180, [122, 123, 123, 124]), // A5 横跨 P4 右缘 x=124
    ...band(190, [137, 138, 138, 139]), // A6 横跨 P5 左缘 x=138
    ...band(200, [80, 81, 81, 82]), // A7 横跨 P8 右缘 x=82
    ...band(232, [55, 56, 56, 57]), // A8 横跨 P7 左缘 x=56
  ]),
  expected: Object.freeze({ clicks: 32, bands: 8, calls: 8, area: 24 }),
  requiresBandStructure: true,
});

/** 场景 B：45 个坐标，扫描带错开（行位交错、左右边缘交错）。 */
export const SCENARIO_B = Object.freeze({
  id: 'B-45-staggered',
  title: '场景 B · 45 次点选 / 错开的 8 条带',
  description:
    '换成 45 个坐标：8 条带的扫描行与左右位置全部错开，每带仍含重复与相邻点；两项上限同时成立。',
  coords: Object.freeze([
    ...band(42, [160, 161, 161, 162, 163, 164]), // B1 P1 右缘 x=162（6 点，宽 5）
    ...band(88, [232, 233, 233, 234, 235]), // B2 P6 右缘 x=234（5 点，宽 4）
    ...band(96, [35, 36, 36, 37, 38]), // B3 P2 左缘 x=36（5 点，宽 4）
    ...band(134, [212, 213, 213, 214, 215, 216]), // B4 P3 右缘 x=214（6 点，宽 5）
    ...band(172, [25, 26, 26, 27, 28]), // B5 P4 左缘 x=26（5 点，宽 4）
    ...band(184, [210, 211, 211, 212, 213, 214]), // B6 P5 右缘 x=212（6 点，宽 5）
    ...band(212, [15, 16, 16, 17, 18, 19]), // B7 P8 左缘 x=16（6 点，宽 5）
    ...band(216, [176, 177, 177, 178, 179, 180]), // B8 P7 右缘 x=178（6 点，宽 5，青绿衬板上）
  ]),
  expected: Object.freeze({ clicks: 45, bands: 8, calls: 8, area: 37 }),
  requiresBandStructure: true,
});

/** 空批次：没有任何点选。 */
export const CASE_EMPTY = Object.freeze({
  id: 'boundary-empty',
  title: '边界 · 空批次',
  coords: Object.freeze([]),
  expected: Object.freeze({ clicks: 0, bands: 0, calls: 0, area: 0 }),
});

/** 画布四角/单像素边界（左上与右下）。 */
export const CASE_CORNERS = Object.freeze({
  id: 'boundary-corners',
  title: '边界 · 画布角点 (0,0) 与 (255,255)',
  coords: Object.freeze([
    { x: 0, y: 0 },
    { x: 255, y: 255 },
  ]),
  expected: Object.freeze({ clicks: 2, bands: 2, calls: 2, area: 2 }),
});

/** 32 次点选全部是同一坐标：去重后只允许 1 次 1×1 回读。 */
export const CASE_ALL_DUPLICATE = Object.freeze({
  id: 'boundary-all-duplicate',
  title: '边界 · 32 次同一点重复点选',
  coords: Object.freeze(Array.from({ length: 32 }, () => ({ x: 128, y: 128 }))),
  expected: Object.freeze({ clicks: 32, bands: 1, calls: 1, area: 1 }),
});

/** 单条 12 列连续短带，且横跨 P1 右缘 x=162（158..169）。 */
export const CASE_ROW_12 = Object.freeze({
  id: 'boundary-row-width-12',
  title: '边界 · 单条 12 列连续扫描带',
  coords: Object.freeze(Array.from({ length: 12 }, (_, k) => ({ x: 158 + k, y: 64 }))),
  expected: Object.freeze({ clicks: 12, bands: 1, calls: 1, area: 12 }),
});

/** 2×2 邻接方块：纵向合并为一个 2×2 矩形（1 次调用 / 4 像素）。 */
export const CASE_BLOCK_2X2 = Object.freeze({
  id: 'boundary-block-2x2',
  title: '边界 · 2×2 相邻方块（纵向合并）',
  coords: Object.freeze([
    { x: 100, y: 100 },
    { x: 101, y: 100 },
    { x: 100, y: 101 },
    { x: 101, y: 101 },
  ]),
  expected: Object.freeze({ clicks: 4, bands: 2, calls: 1, area: 4 }),
});

/**
 * 上限等值边界：8 条带、每带恰好 12 个连续列 ->
 * 8 次调用、面积 8×12 = 96，正好等于题面上限（<= 必须通过）。
 */
export function buildCapExactCase() {
  const coords = [];
  for (let b = 0; b < 8; b += 1) {
    const y = 16 + b * 30; // 16,46,...,226，行互不相邻
    const x0 = 12 + b * 28; // 12,40,...,208；12 列终点 <= 219
    for (let k = 0; k < 12; k += 1) coords.push({ x: x0 + k, y });
  }
  return Object.freeze({
    id: 'boundary-cap-exact-96',
    title: '边界 · 8 带 × 12 列 = 面积 96（上限等值）',
    coords: Object.freeze(coords),
    expected: Object.freeze({ clicks: 96, bands: 8, calls: 8, area: 96 }),
  });
}

/** 面积越界：8 带 × 13 列 = 104（调用仍为 8）。 */
export function buildCapAreaOverCase() {
  const coords = [];
  for (let b = 0; b < 8; b += 1) {
    const y = 18 + b * 29;
    const x0 = 10 + b * 28; // 末带 x0=206，13 列覆盖到 218
    for (let k = 0; k < 13; k += 1) coords.push({ x: x0 + k, y });
  }
  return Object.freeze({
    id: 'boundary-cap-area-over',
    title: '边界 · 8 带 × 13 列 = 面积 104（面积上限越界）',
    coords: Object.freeze(coords),
    expected: Object.freeze({ clicks: 104, bands: 8, calls: 8, area: 104 }),
  });
}

/** 调用越界：9 个互不相邻的单点 -> 9 次调用 / 9 像素。 */
export const CASE_CALLS_OVER = Object.freeze({
  id: 'boundary-calls-over',
  title: '边界 · 9 条单像素带（调用上限越界）',
  coords: Object.freeze(
    Array.from({ length: 9 }, (_, b) => ({ x: 128, y: 20 + b * 24 }))
  ),
  expected: Object.freeze({ clicks: 9, bands: 9, calls: 9, area: 9 }),
});

/** 顺序保持压力用例：把场景 A 的点击顺序整体反转，结果必须按反转顺序回填。 */
export const CASE_REVERSED_A = Object.freeze({
  id: 'order-reversed-A',
  title: '顺序 · 场景 A 点击序列整体反转',
  coords: Object.freeze([...SCENARIO_A.coords].reverse()),
  expected: Object.freeze({ clicks: 32, bands: 8, calls: 8, area: 24 }),
  baseScenarioId: SCENARIO_A.id,
  requiresBandStructure: true,
});

/** 供页面/测试统一遍历的规定批次。 */
export const PRIMARY_SCENARIOS = Object.freeze([SCENARIO_A, SCENARIO_B]);

/** 全部确定性用例（Node 套件与浏览器报告共用）。 */
export function allCases() {
  return [
    SCENARIO_A,
    SCENARIO_B,
    CASE_EMPTY,
    CASE_CORNERS,
    CASE_ALL_DUPLICATE,
    CASE_ROW_12,
    CASE_BLOCK_2X2,
    buildCapExactCase(),
    buildCapAreaOverCase(),
    CASE_CALLS_OVER,
    CASE_REVERSED_A,
  ];
}
