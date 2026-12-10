// 纯几何模块：不依赖 DOM，可同时被浏览器控制器与 Node 单元测试引用。
// 角度约定：angleDeg 表示自 12 点钟方向起、沿屏幕顺时针方向的角度（度）。
// 屏幕坐标系 x 向右、y 向下，因此 CSS rotate(正角度) 与本约定方向一致。

export const TICK_COUNT = 37;
export const TICK_SPACING = 360 / TICK_COUNT;
export const DEFAULT_HIT_RADIUS = 14;

/** 把任意角度归一化到 [0, 360)。 */
export function norm360(deg) {
  const n = deg % 360;
  return n < 0 ? n + 360 : n;
}

/** 数学模运算（结果恒为非负）。 */
export function mod(n, m) {
  return ((n % m) + m) % m;
}

/**
 * 屏幕点 (x, y) 相对中心的方位角：
 * 12 点为 0°，顺时针递增，取值 [0, 360)。
 * 中心点没有方位角，返回 null。
 */
export function screenAngle(center, x, y) {
  const dx = x - center.x;
  const dy = y - center.y;
  if (dx === 0 && dy === 0) return null;
  // atan2(东向分量, 北向分量)：东 = +x，北 = -y
  return norm360((Math.atan2(dx, -dy) * 180) / Math.PI);
}

/**
 * 给定盘面旋转角 rotationDeg 时，tickIndex 号刻线的静止几何中心。
 */
export function tickPoint(center, radius, tickIndex, rotationDeg) {
  const k = mod(tickIndex, TICK_COUNT);
  const theta = ((norm360(rotationDeg) + k * TICK_SPACING) * Math.PI) / 180;
  return {
    x: center.x + radius * Math.sin(theta),
    y: center.y - radius * Math.cos(theta),
  };
}

/**
 * 找到离屏幕点 (x, y) 最近的刻线：
 * 返回 { index, distance, point }，中心点返回 null。
 */
export function nearestTick(center, radius, x, y, rotationDeg) {
  const phi = screenAngle(center, x, y);
  if (phi === null) return null;
  const raw = norm360(phi - norm360(rotationDeg)) / TICK_SPACING;
  const index = mod(Math.round(raw), TICK_COUNT);
  const point = tickPoint(center, radius, index, rotationDeg);
  const distance = Math.hypot(x - point.x, y - point.y);
  return { index, distance, point };
}

/**
 * 按屏幕坐标点选刻线：
 * 命中（与最近刻线中心距离 <= hitRadius）返回原刻号 0..36，否则返回 null。
 */
export function readAt(center, radius, x, y, rotationDeg, options = {}) {
  const hitRadius = options.hitRadius ?? DEFAULT_HIT_RADIUS;
  const nearest = nearestTick(center, radius, x, y, rotationDeg);
  if (nearest === null) return null;
  return nearest.distance <= hitRadius ? nearest.index : null;
}
