// 纯几何单元测试（Node 内置 test runner，无第三方依赖）。
// 运行：node --test tests/math.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';

import {
  TICK_COUNT,
  TICK_SPACING,
  DEFAULT_HIT_RADIUS,
  norm360,
  mod,
  screenAngle,
  tickPoint,
  nearestTick,
  readAt,
} from '../src/geometry.js';

const C = { x: 200, y: 200 };
const R = 80;
const approx = (a, b, eps = 1e-9) => assert.ok(Math.abs(a - b) <= eps, `${a} !≈ ${b}`);
const approxPt = (p, q, eps = 1e-9) => {
  approx(p.x, q.x, eps);
  approx(p.y, q.y, eps);
};

test('常量：37 刻线，角距为 360/37 度', () => {
  assert.equal(TICK_COUNT, 37);
  approx(TICK_SPACING, 360 / 37);
});

test('题目样例：0 号刻线随 0→90→180→90 度顺时针序列落在指定屏幕坐标', () => {
  const expected = [
    { rot: 0,   pt: { x: 200, y: 120 } },
    { rot: 90,  pt: { x: 280, y: 200 } },
    { rot: 180, pt: { x: 200, y: 280 } },
    { rot: 90,  pt: { x: 280, y: 200 } }, // 第三步反向回拨
  ];
  for (const { rot, pt } of expected) {
    approxPt(tickPoint(C, R, 0, rot), pt, 1e-10);
  }
});

test('screenAngle 方位角约定：12 点=0°，顺时针递增', () => {
  approx(screenAngle(C, 200, 120), 0);     // 北
  approx(screenAngle(C, 280, 200), 90);    // 东
  approx(screenAngle(C, 200, 280), 180);   // 南
  approx(screenAngle(C, 120, 200), 270);   // 西
  assert.equal(screenAngle(C, C.x, C.y), null); // 中心无方位
});

test('norm360 / mod 处理负值与多圈角度', () => {
  approx(norm360(-90), 270);
  approx(norm360(450), 90);
  approx(norm360(-450), 270);
  assert.equal(mod(-1, 37), 36);
  assert.equal(mod(37, 37), 0);
});

test('37 个刻线位置互异且都在半径 80 的圆周上', () => {
  const seen = new Set();
  for (let i = 0; i < TICK_COUNT; i++) {
    const p = tickPoint(C, R, i, 0);
    approx(Math.hypot(p.x - C.x, p.y - C.y), R, 1e-9);
    const key = `${p.x.toFixed(6)},${p.y.toFixed(6)}`;
    assert.equal(seen.has(key), false, `刻线 ${i} 位置重复`);
    seen.add(key);
  }
});

test('相邻刻线角距等于 360/37 度（以 i=0 与 i=1 验证）', () => {
  const p0 = tickPoint(C, R, 0, 0);
  const p1 = tickPoint(C, R, 1, 0);
  const a0 = screenAngle(C, p0.x, p0.y);
  const a1 = screenAngle(C, p1.x, p1.y);
  approx(norm360(a1 - a0), TICK_SPACING);
});

test('整盘旋转后在每个刻线自身的屏幕坐标点选，读数恒为原刻号（37 号 × 多组角度）', () => {
  const rotations = [0, 90, 180, 270, 360, -90, 720, TICK_SPACING, 123.456];
  for (const rot of rotations) {
    for (let i = 0; i < TICK_COUNT; i++) {
      const p = tickPoint(C, R, i, rot);
      assert.equal(
        readAt(C, R, p.x, p.y, rot),
        i,
        `旋转 ${rot}° 时点选 ${i} 号位置应读回 ${i}`,
      );
    }
  }
});

test('边界：恰在命中半径上命中，超出 1 像素即未命中', () => {
  const p = tickPoint(C, R, 5, 33);
  assert.equal(readAt(C, R, p.x, p.y, 33, { hitRadius: DEFAULT_HIT_RADIUS }), 5);
  // 沿径向外侧偏移
  const vx = (p.x - C.x) / R;
  const vy = (p.y - C.y) / R;
  const onEdge = { x: p.x + vx * DEFAULT_HIT_RADIUS, y: p.y + vy * DEFAULT_HIT_RADIUS };
  assert.equal(readAt(C, R, onEdge.x, onEdge.y, 33), 5, '命中半径边界（含等于）应命中');
  const beyond = { x: onEdge.x + vx, y: onEdge.y + vy };
  assert.equal(readAt(C, R, beyond.x, beyond.y, 33), null, '超出半径 1px 应未命中');
});

test('边界：点圆盘中心与远处空白均返回 null', () => {
  assert.equal(readAt(C, R, C.x, C.y, 42), null);
  assert.equal(readAt(C, R, 0, 0, 42), null);
  assert.equal(readAt(C, R, C.x + R * 3, C.y, 42), null);
});

test('边界：两刻线正中间的点归属最近刻线，距离为半弦长，两邻号距离相同', () => {
  const rot = 60;
  const midAngle = rot + TICK_SPACING / 2;
  const theta = (midAngle * Math.PI) / 180;
  const mid = { x: C.x + R * Math.sin(theta), y: C.y - R * Math.cos(theta) };
  const nearest = nearestTick(C, R, mid.x, mid.y, rot);
  // 半弦长 = 2R sin(相邻刻线夹角 / 4)
  const halfChord = 2 * R * Math.sin(((TICK_SPACING / 4) * Math.PI) / 180);
  approx(nearest.distance, halfChord, 1e-9);
  // 与两个相邻刻线的真实距离相等（中点落在 index-1 与 index 之间）
  const pA = tickPoint(C, R, nearest.index, rot);
  const pB = tickPoint(C, R, mod(nearest.index - 1, TICK_COUNT), rot);
  approx(Math.hypot(mid.x - pA.x, mid.y - pA.y), halfChord, 1e-9);
  approx(Math.hypot(mid.x - pB.x, mid.y - pB.y), halfChord, 1e-9);
  // 与 pA、pB 相比，再隔一格的刻线明显更远（验证不是随便取等）
  const pC = tickPoint(C, R, mod(nearest.index + 1, TICK_COUNT), rot);
  assert.ok(Math.hypot(mid.x - pC.x, mid.y - pC.y) > halfChord * 2);
  // 半弦长约 6.8px，在默认命中半径内仍可读
  assert.equal(readAt(C, R, mid.x, mid.y, rot), nearest.index);
  assert.equal(readAt(C, R, mid.x, mid.y, rot, { hitRadius: halfChord / 2 }), null);
});

test('顺时针一圈（+360）后位置与读数完全复原', () => {
  for (let i = 0; i < TICK_COUNT; i++) {
    approxPt(tickPoint(C, R, i, 360), tickPoint(C, R, i, 0), 1e-9);
    const p = tickPoint(C, R, i, 360);
    assert.equal(readAt(C, R, p.x, p.y, 360), i);
  }
});

test('连续序列 +360 再 -90：净 +270，与直接转 270 几何一致', () => {
  for (let i = 0; i < TICK_COUNT; i++) {
    approxPt(tickPoint(C, R, i, 360 - 90), tickPoint(C, R, i, 270), 1e-9);
  }
});

test('多圈累计角与单圈同余角位置一致（450° ≡ 90°）', () => {
  approxPt(tickPoint(C, R, 0, 450), { x: 280, y: 200 }, 1e-9);
  approxPt(tickPoint(C, R, 0, -270), { x: 280, y: 200 }, 1e-9);
});

test('浮点抖动：刻线坐标附近微小扰动仍稳定读回原号', () => {
  const p = tickPoint(C, R, 36, 175);
  for (const [dx, dy] of [[0.5, 0], [-0.5, 0.3], [0.9, -0.9]]) {
    assert.equal(readAt(C, R, p.x + dx, p.y + dy, 175), 36);
  }
});
