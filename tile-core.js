/*!
 * 3×2 六色版辊 · 相位平铺核心（无依赖，浏览器 / Node 通用）
 *
 * 题面映射（与随附样例一致）：
 *   输出像素 (x, y) 的素材格坐标为
 *     col = ((x - originX) mod 3)
 *     row = ((y - originY) mod 2)
 *   其中 mod 为欧几里得取模，结果始终落在 [0, cols) / [0, rows)，
 *   因而原点为负坐标时跨接缝相位仍然连续。
 *
 * 样例：reds = [10,40,70, 100,130,160]（行优先，前 3 个为第 0 行），
 *       origin = (-2, 1) 时输出首行 x=0..2 的红度为 [160,100,130]。
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.TileCore = factory();
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  var COLS = 3;
  var ROWS = 2;
  var CELL_COUNT = COLS * ROWS;

  var WIDTH_MIN = 1;
  var WIDTH_MAX = 111; // 题面：输出区宽可达 111 像素
  var HEIGHT_MIN = 1;
  var HEIGHT_MAX = 24;
  var ORIGIN_LIMIT = 100000;
  var RED_MIN = 0;
  var RED_MAX = 255;
  var ALPHA = 255;

  // 随附公开样例的原始六色红度（行优先）。
  var DEFAULT_REDS = [10, 40, 70, 100, 130, 160];

  /** 欧几里得取模：负被除数也返回非负余数。 */
  function mod(n, m) {
    return ((n % m) + m) % m;
  }

  function isFiniteNumber(v) {
    return typeof v === 'number' && Number.isFinite(v);
  }

  /** 把任意输入规范化为 [min, max] 内的整数；非法时回退 fallback。 */
  function normalizeInt(value, min, max, fallback) {
    var n = isFiniteNumber(value) ? value : parseInt(value, 10);
    if (!Number.isFinite(n)) return fallback;
    var rounded = Math.trunc(n);
    if (rounded < min) return min;
    if (rounded > max) return max;
    return rounded;
  }

  function normalizeOriginX(v) {
    return normalizeInt(v, -ORIGIN_LIMIT, ORIGIN_LIMIT, -2);
  }
  function normalizeOriginY(v) {
    return normalizeInt(v, -ORIGIN_LIMIT, ORIGIN_LIMIT, 1);
  }
  function normalizeWidth(v) {
    return normalizeInt(v, WIDTH_MIN, WIDTH_MAX, 12);
  }
  function normalizeHeight(v) {
    return normalizeInt(v, HEIGHT_MIN, HEIGHT_MAX, 4);
  }
  function normalizeRed(v) {
    return normalizeInt(v, RED_MIN, RED_MAX, 0);
  }

  function normalizeReds(reds) {
    var out = new Array(CELL_COUNT);
    for (var i = 0; i < CELL_COUNT; i++) {
      out[i] = normalizeRed(Array.isArray(reds) ? reds[i] : DEFAULT_REDS[i]);
    }
    return out;
  }

  /** 输出坐标 -> 素材格坐标（保持跨接缝相位）。 */
  function tileCoord(x, y, originX, originY, cols, rows) {
    cols = cols || COLS;
    rows = rows || ROWS;
    return {
      col: mod(x - originX, cols),
      row: mod(y - originY, rows)
    };
  }

  /** 第 index 个素材格的合成 RGBA：题面只给定红度，故 G=B=0、A=255。 */
  function materialRGBA(reds, index) {
    return [normalizeRed(reds[index]), 0, 0, ALPHA];
  }

  /** 构造某一输出整行的 RGBA 数组：[[r,g,b,a], ...]，长度为 width。 */
  function buildRowRGBA(reds, originX, originY, y, width, cols, rows) {
    cols = cols || COLS;
    rows = rows || ROWS;
    reds = normalizeReds(reds);
    width = normalizeWidth(width);
    var out = new Array(width);
    for (var x = 0; x < width; x++) {
      var c = tileCoord(x, y, originX, originY, cols, rows);
      out[x] = materialRGBA(reds, c.row * cols + c.col);
    }
    return out;
  }

  /** 构造整帧的 RGBA 字节（行优先，长度 width*height*4），可直接放入 ImageData。 */
  function buildFrameBytes(reds, originX, originY, width, height, cols, rows) {
    cols = cols || COLS;
    rows = rows || ROWS;
    reds = normalizeReds(reds);
    width = normalizeWidth(width);
    height = normalizeHeight(height);
    var bytes = new Uint8ClampedArray(width * height * 4);
    var p = 0;
    for (var y = 0; y < height; y++) {
      for (var x = 0; x < width; x++) {
        var c = tileCoord(x, y, originX, originY, cols, rows);
        var rgba = materialRGBA(reds, c.row * cols + c.col);
        bytes[p++] = rgba[0];
        bytes[p++] = rgba[1];
        bytes[p++] = rgba[2];
        bytes[p++] = rgba[3];
      }
    }
    return bytes;
  }

  /**
   * 接缝边界位置：素材块左/上边缘在输出像素坐标系中的整数坐标 b，
   * 满足 b ≡ origin (mod period)，且 0 <= b <= span。
   * 例如 originX=-2、period=3 时返回 [1, 4, 7, ...]，
   * 即样例中 x=0 取素材第 2 列、x=1 回到第 0 列的那条接缝。
   */
  function seamPositions(origin, period, span) {
    var first = mod(origin, period);
    var positions = [];
    for (var b = first; b <= span; b += period) positions.push(b);
    return positions;
  }

  /** 红度序列（便于测试与界面读数）。 */
  function rowReds(reds, originX, originY, y, width, cols, rows) {
    return buildRowRGBA(reds, originX, originY, y, width, cols, rows)
      .map(function (px) { return px[0]; });
  }

  /**
   * 相位不变量：原点平移恰好一个（或多个）素材周期时，整帧完全相同。
   * 用于证明“跨接缝的相位”不依赖原点落在哪个周期。
   */
  function framesEqualUnderPeriodShift(reds, ox, oy, width, height) {
    var a = buildFrameBytes(reds, ox, oy, width, height);
    var b = buildFrameBytes(reds, ox + COLS, oy + ROWS, width, height);
    if (a.length !== b.length) return false;
    for (var i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
    return true;
  }

  return {
    COLS: COLS,
    ROWS: ROWS,
    CELL_COUNT: CELL_COUNT,
    WIDTH_MIN: WIDTH_MIN,
    WIDTH_MAX: WIDTH_MAX,
    HEIGHT_MIN: HEIGHT_MIN,
    HEIGHT_MAX: HEIGHT_MAX,
    ORIGIN_LIMIT: ORIGIN_LIMIT,
    RED_MIN: RED_MIN,
    RED_MAX: RED_MAX,
    ALPHA: ALPHA,
    DEFAULT_REDS: DEFAULT_REDS.slice(),
    mod: mod,
    normalizeInt: normalizeInt,
    normalizeOriginX: normalizeOriginX,
    normalizeOriginY: normalizeOriginY,
    normalizeWidth: normalizeWidth,
    normalizeHeight: normalizeHeight,
    normalizeRed: normalizeRed,
    normalizeReds: normalizeReds,
    tileCoord: tileCoord,
    materialRGBA: materialRGBA,
    buildRowRGBA: buildRowRGBA,
    buildFrameBytes: buildFrameBytes,
    seamPositions: seamPositions,
    rowReds: rowReds,
    framesEqualUnderPeriodShift: framesEqualUnderPeriodShift
  };
});
