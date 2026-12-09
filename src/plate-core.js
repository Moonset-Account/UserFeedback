/**
 * 底片巡看预览 —— 共享核心逻辑（无 DOM 依赖）
 *
 * 浏览器（<script type="module">）与 Node（node:test）共用同一份实现，
 * 保证测试核验的数学/序列规则就是页面实际运行的规则。
 *
 * 题面固定事实（见 PROBLEM.md 原文）：
 *  - 底片初始 CSS 尺寸 31 × 17；
 *  - 巡看只做水平方向平移，位移含 1/4 CSS 像素；
 *  - 中途（24 次记录的第 12 次之后）尺寸改为 36 × 15，随后继续移动；
 *  - 导出倍率 ∈ {1.25, 1.5, 2}；物理宽高 = 实际宽高 × 倍率后的最近整数；
 *  - 右下角校准色必须始终完整、可读；
 *  - 24 次平移的朴素实现会“重建并重绘”底片 24 次；目标是初次出现 + 一次
 *    尺寸改变全过程中重建重绘 ≤ 2 次；换成 37 次平移仍须尺寸正确、边角完整。
 */

export const PLATE_SIZES = Object.freeze({
  initial: Object.freeze({ width: 31, height: 17, label: '31×17（初始）' }),
  resized: Object.freeze({ width: 36, height: 15, label: '36×15（中途改尺寸）' }),
});

export const EXPORT_SCALES = Object.freeze([1.25, 1.5, 2]);

/** 四分之一像素网格单位：1 Q = 0.25 CSS px。 */
export const QUARTER_PX = 0.25;

/** 右下角校准色（合成输入，纯洋红，便于像素级核验）。 */
export const CALIBRATION_COLOR = Object.freeze({
  r: 255,
  g: 0,
  b: 255,
  hex: '#FF00FF',
  name: '校准洋红',
});

/** 屏幕上底片内校准色块的 CSS 边长与距右下角的内边距（整数 CSS 像素）。 */
export const CAL_CSS_SIZE = 3;
export const CAL_CSS_INSET = 1;

/**
 * 平移步长图案，单位为 1/4 CSS px：
 * 依次为 0.25 / 0.5 / 0.25 / 0.75 px 的水平步长，循环使用。
 * 所有位移都落在四分之一像素网格上，且必然出现 .25 / .5 / .75 三种小数。
 */
export const STEP_PATTERN_Q = Object.freeze([1, 2, 1, 3]);

/** 舞台四周留白（CSS px），用于保证任何记录下整张底片（含右下角校准色）都在视窗内。 */
export const STAGE_PADDING = 10;

/** 题面 canonical 记录数与扩展核验记录数。 */
export const CANONICAL_TOTAL = 24;
export const EXTENDED_TOTAL = 37;

/** 最近整数（题面“最近整数”；JS Math.round 对 .5 向正方向取整，如 46.5→47）。 */
export function nearestInt(value) {
  if (!Number.isFinite(value)) throw new RangeError(`nearestInt: 非法数值 ${value}`);
  return Math.round(value);
}

function assertPositiveNumber(name, value) {
  if (typeof value !== 'number' || !Number.isFinite(value) || value <= 0) {
    throw new RangeError(`${name} 必须是正数，收到 ${String(value)}`);
  }
}

/**
 * 导出画布的物理宽高：实际 CSS 宽/高分别乘倍率后取最近整数。
 * 例：31×17 @1.5 -> 47×26（46.5 与 25.5 均按最近整数进位）。
 */
export function physicalDimensions(cssWidth, cssHeight, scale) {
  assertPositiveNumber('cssWidth', cssWidth);
  assertPositiveNumber('cssHeight', cssHeight);
  assertPositiveNumber('scale', scale);
  return Object.freeze({
    width: nearestInt(cssWidth * scale),
    height: nearestInt(cssHeight * scale),
  });
}

/**
 * 屏幕底片坐标系（CSS px）中，右下角校准色块的整数矩形。
 * 例如 31×17 -> {x:27,y:13,w:3,h:3}，右/下边缘分别落在第 30/15 行像素内，
 * 与底片右/下边界（31/17）保持 1px 内边距。
 */
export function calibrationCssRect(cssWidth, cssHeight) {
  assertPositiveNumber('cssWidth', cssWidth);
  assertPositiveNumber('cssHeight', cssHeight);
  const size = CAL_CSS_SIZE;
  const inset = CAL_CSS_INSET;
  const x = cssWidth - inset - size;
  const y = cssHeight - inset - size;
  if (x < 0 || y < 0) throw new RangeError('底片尺寸过小，无法容纳校准色块');
  return Object.freeze({ x, y, w: size, h: size, unit: 'css' });
}

/**
 * 导出物理画布坐标系（整数物理像素）中，校准色块的安全矩形。
 *
 * 关键边界处理：画布宽高是 round(w*scale)/round(h*scale) 的整数，
 * 若仍按未取整的 CSS×scale 分数坐标绘制右下角色块，色块可能越过
 * 整数画布边界被裁剪（例如 17×1.25=21.25）。这里把色块边长、内边距
 * 先换算并取整到物理像素，再用整数坐标贴右下角放置，保证：
 *   x >= 0, y >= 0, x+w <= W, y+h <= H，且色块至少 2×2 物理像素可读。
 */
export function calibrationPhysicalRect(cssWidth, cssHeight, scale) {
  const { width: W, height: H } = physicalDimensions(cssWidth, cssHeight, scale);
  const size = Math.max(2, nearestInt(CAL_CSS_SIZE * scale));
  const inset = Math.max(1, nearestInt(CAL_CSS_INSET * scale));
  const x = W - inset - size;
  const y = H - inset - size;
  if (x < 0 || y < 0 || x + size > W || y + size > H) {
    throw new RangeError(
      `校准色块超出物理画布: rect=(${x},${y},${size},${size}) canvas=${W}×${H}`,
    );
  }
  return Object.freeze({ x, y, w: size, h: size, W, H, unit: 'physical' });
}

/** 一次巡看中，尺寸改变发生在第 changeAfter 次平移之后（中途）。 */
export function changeAfterFor(total) {
  if (!Number.isInteger(total) || total < 2) {
    throw new RangeError(`total 必须是 >=2 的整数，收到 ${String(total)}`);
  }
  return Math.floor(total / 2); // 24->12，37->18
}

/**
 * 生成确定性的水平平移记录（合成输入，无随机数、无外部数据）。
 *
 * 每条记录：
 *  index   第几次平移（1 起）
 *  deltaQ  本次步长（1/4px 单位，带方向）
 *  xQ/xPx  累计水平位移（Q 单位 / CSS px），始终在四分之一像素网格
 *  phase   'before'（仍为初始 31×17）| 'after'（已改为 36×15）
 *  width/height 该条记录执行时底片的实际 CSS 尺寸
 *
 * 路径形态：前半段按图案向右扫描，尺寸在中点切换；后半段同图案反向
 * 回扫。24 条的累计 xQ 为题面记录的 canonical 固定序列（见测试钉死）。
 */
export function buildPatrolRecords(total) {
  const changeAfter = changeAfterFor(total);
  const records = [];
  let xQ = 0;
  for (let i = 0; i < total; i += 1) {
    const before = i < changeAfter;
    const direction = before ? 1 : -1;
    const deltaQ = STEP_PATTERN_Q[i % STEP_PATTERN_Q.length] * direction;
    xQ += deltaQ;
    const size = before ? PLATE_SIZES.initial : PLATE_SIZES.resized;
    records.push(
      Object.freeze({
        index: i + 1,
        deltaQ,
        xQ,
        xPx: xQ * QUARTER_PX,
        phase: before ? 'before-resize' : 'after-resize',
        width: size.width,
        height: size.height,
      }),
    );
  }
  return Object.freeze(records);
}

/**
 * 根据整段记录（含两个尺寸阶段）计算巡看舞台的几何，使每一条记录下
 * 底片矩形及其右下角校准色都完整落在舞台视窗内（含 padding 留白）。
 * 返回的 anchorX/anchorY 是底片运动包装层在舞台中的初始左上位置；
 * 运行时再叠加 record.xPx 的水平 transform。
 */
export function computeStageGeometry(records, padding = STAGE_PADDING) {
  if (!Array.isArray(records) || records.length === 0) {
    throw new RangeError('records 必须是非空数组');
  }
  let minLeftRel = Infinity; // 相对锚点的最小左边缘（xPx）
  let maxRightRel = -Infinity; // 相对锚点的最大右边缘（xPx + width）
  let maxHeight = 0;
  for (const r of records) {
    minLeftRel = Math.min(minLeftRel, r.xPx);
    maxRightRel = Math.max(maxRightRel, r.xPx + r.width);
    maxHeight = Math.max(maxHeight, r.height);
  }
  const anchorX = padding - minLeftRel; // 让最左位置恰好距舞台左边 padding
  const anchorY = padding;
  // 舞台尺寸取整数 CSS px（向上取整），保证不产生分数视窗边界。
  const width = Math.ceil(maxRightRel - minLeftRel) + padding * 2;
  const height = maxHeight + padding * 2;
  return Object.freeze({
    width,
    height,
    anchorX,
    anchorY,
    padding,
    minLeftRel,
    maxRightRel,
  });
}

/**
 * 计算某条记录下，右下角校准色块在“舞台坐标系”中的矩形（CSS px）。
 * 用于边界/包含关系核验：rect 必须完全位于 [0, stage.width]×[0, stage.height]。
 */
export function calibrationStageRect(record, geometry) {
  const cssRect = calibrationCssRect(record.width, record.height);
  const left = geometry.anchorX + record.xPx + cssRect.x;
  const top = geometry.anchorY + cssRect.y;
  return Object.freeze({
    x: left,
    y: top,
    w: cssRect.w,
    h: cssRect.h,
    right: left + cssRect.w,
    bottom: top + cssRect.h,
  });
}

/** 判断矩形是否完整包含在舞台内（边界条件核验用）。 */
export function rectInsideStage(rect, geometry) {
  return (
    rect.x >= 0 &&
    rect.y >= 0 &&
    rect.right <= geometry.width &&
    rect.bottom <= geometry.height
  );
}

/**
 * 与 DOM/渲染无关的巡看编排器：按记录顺序驱动适配器钩子。
 *  - onStart(initialSize)：初次出现（适配器可在此构建/复用缓存表面）；
 *  - onResize(resizedSize, meta)：中点一次尺寸改变；
 *  - onMove(record)：每次平移（正确实现里只应写 transform，绝不重建底片）；
 *  - sleep：每条记录后的等待（测试注入立即 resolve）。
 * 返回记录与中点位置，便于测试断言。
 */
export async function runPatrol(options = {}) {
  const { total = CANONICAL_TOTAL, onStart, onResize, onMove, sleep } = options;
  const records = buildPatrolRecords(total);
  const changeAfter = changeAfterFor(total);
  const wait = typeof sleep === 'function' ? sleep : () => Promise.resolve();

  if (typeof onStart === 'function') await onStart(PLATE_SIZES.initial, { total });
  for (let i = 0; i < records.length; i += 1) {
    if (i === changeAfter && typeof onResize === 'function') {
      await onResize(PLATE_SIZES.resized, { afterRecord: changeAfter, total });
    }
    const record = records[i];
    if (typeof onMove === 'function') await onMove(record, i);
    await wait(record, i);
  }
  return { records, changeAfter };
}

/** 把 CSS px 位移格式化为带符号、固定两位小数的字符串（如 5.25 / -0.50）。 */
export function formatPx(value) {
  const v = Math.abs(value) < 1e-9 ? 0 : value;
  return `${v > 0 ? '+' : v < 0 ? '-' : ''}${Math.abs(v).toFixed(2)}px`;
}
