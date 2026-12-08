// 基础几何工具：点 / 环（多边形轮廓）/ 包围盒 / 确定性随机。
// 纯函数、无 DOM 依赖，可同时被浏览器与 Node 测试直接导入。

/** 浮点比较容差（设计坐标单位为 px）。 */
export const EPS = 1e-7;

export function clamp(v, lo, hi) {
  return v < lo ? lo : v > hi ? hi : v;
}

/** 确定性 PRNG（mulberry32），保证样本可复现，不依赖任何外部数据。 */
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

/** 环的包围盒。ring 为 [[x, y], ...]，不要求闭合（首尾不重复）。 */
export function ringBounds(ring) {
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const [x, y] of ring) {
    if (x < minX) minX = x;
    if (y < minY) minY = y;
    if (x > maxX) maxX = x;
    if (y > maxY) maxY = y;
  }
  return { minX, minY, maxX, maxY };
}

export function boundsContains(b, p) {
  return (
    p.x >= b.minX - EPS &&
    p.y >= b.minY - EPS &&
    p.x <= b.maxX + EPS &&
    p.y <= b.maxY + EPS
  );
}

/** 有向面积的两倍（代数符号即环在当前坐标系中的绕向）。 */
export function signedArea2(ring) {
  let s = 0;
  for (let i = 0; i < ring.length; i += 1) {
    const [x1, y1] = ring[i];
    const [x2, y2] = ring[(i + 1) % ring.length];
    s += x1 * y2 - x2 * y1;
  }
  return s;
}

/**
 * 判断点 p 是否落在线段 a-b 上（含端点），使用距离容差处理浮点。
 * 这是“轮廓边界归属”约定的基础：落在轮廓边上的点视为命中该轮廓。
 */
export function pointOnSegment(p, a, b, tol = 1e-6) {
  const ax = a[0];
  const ay = a[1];
  const bx = b[0];
  const by = b[1];
  const dx = bx - ax;
  const dy = by - ay;
  const len = Math.hypot(dx, dy);
  if (len === 0) {
    return Math.hypot(p.x - ax, p.y - ay) <= tol;
  }
  // 到直线的垂直距离
  const cross = Math.abs((p.x - ax) * dy - (p.y - ay) * dx);
  if (cross > tol * Math.max(1, len)) return false;
  // 投影参数需落在 [0,1]
  const t = ((p.x - ax) * dx + (p.y - ay) * dy) / (len * len);
  return t >= -1e-9 && t <= 1 + 1e-9;
}

/**
 * 精确轮廓命中检查（优化引擎使用）：射线法 Point-in-Polygon。
 * 先做边界判定（边上算命中），再做水平射线穿越计数。
 * 每次调用对应题面所计数的“一次精确轮廓命中检查”。
 */
export function pointInRing(p, ring) {
  const n = ring.length;
  for (let i = 0; i < n; i += 1) {
    if (pointOnSegment(p, ring[i], ring[(i + 1) % n])) return true;
  }
  let inside = false;
  for (let i = 0; i < n; i += 1) {
    const [xi, yi] = ring[i];
    const [xj, yj] = ring[(i + 1) % n];
    // 边的两端跨射线高度时才求交，避免顶点重复计数
    if ((yi > p.y) !== (yj > p.y)) {
      const xCross = xi + ((p.y - yi) * (xj - xi)) / (yj - yi);
      if (xCross > p.x) inside = !inside;
    }
  }
  return inside;
}

/**
 * 独立的绕数法 Point-in-Polygon（测试 oracle 使用，与射线法实现互不共享代码）。
 * 边界同样按“属于该轮廓”处理，保证两侧约定一致。
 */
export function windingContains(p, ring) {
  const n = ring.length;
  for (let i = 0; i < n; i += 1) {
    if (pointOnSegment(p, ring[i], ring[(i + 1) % n])) return true;
  }
  let wn = 0;
  for (let i = 0; i < n; i += 1) {
    const [ax, ay] = ring[i];
    const [bx, by] = ring[(i + 1) % n];
    // isLeft = 有向边 (a->b) 与 (a->p) 的叉积
    const isLeft = (bx - ax) * (p.y - ay) - (by - ay) * (p.x - ax);
    if (ay <= p.y) {
      if (by > p.y && isLeft > 0) wn += 1;
    } else if (by <= p.y && isLeft < 0) {
      wn -= 1;
    }
  }
  return wn !== 0;
}

/**
 * 环上第 i 条边的内法向单位向量（指向多边形内部一侧）。
 * 对简单凹多边形同样成立：局部边的内侧由环的整体绕向决定。
 */
export function edgeInwardNormal(ring, i) {
  const a = ring[i];
  const b = ring[(i + 1) % ring.length];
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const len = Math.hypot(dx, dy) || 1;
  const orientation = signedArea2(ring) >= 0 ? 1 : -1;
  // 坐标平面中 A>0 为逆时针时，左法向 (-dy, dx) 指向内部；
  // 本项目屏幕坐标下顺时针轮廓的有向面积恰好为正，公式依然自洽。
  return { nx: (orientation * -dy) / len, ny: (orientation * dx) / len };
}

/** 两点中点。 */
export function midpoint(a, b) {
  return { x: (a[0] + b[0]) / 2, y: (a[1] + b[1]) / 2 };
}

/** 通用计时：浏览器与 Node 16 均可用。 */
export function nowMs() {
  if (typeof globalThis !== 'undefined' && globalThis.performance && typeof globalThis.performance.now === 'function') {
    return globalThis.performance.now();
  }
  return Date.now();
}
