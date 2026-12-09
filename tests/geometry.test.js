// tests/geometry.test.js
// 几何核心的 Node 测试（node --test）：正常工况 + 边界条件 + 与独立参考实现交叉校验。
// 运行：node --test tests/geometry.test.js
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  DEFAULT_VIEW,
  PATH_UNITS,
  SAMPLE_ITERATIONS,
  planMarks,
  createPath,
  pointAtArc,
  referenceMarkPositions,
  sampleMarkGeometry,
  createMarkSampler,
} from '../js/geometry.js';

const EPS = 1e-9;

test('路径按独立倍率计算两段屏幕长度（默认 6 / 5）', () => {
  const p = createPath(DEFAULT_VIEW);
  assert.equal(PATH_UNITS.horizontal, 32);
  assert.equal(PATH_UNITS.vertical, 32);
  assert.ok(Math.abs(p.horizontalLength - 32 * 6) < EPS); // 192
  assert.ok(Math.abs(p.verticalLength - 32 * 5) < EPS);   // 160
  assert.ok(Math.abs(p.totalLength - 352) < EPS);
  assert.equal(p.cornerArc, p.horizontalLength);
});

test('非法参数被拒绝：数量 <2 / 非整数、倍率非正', () => {
  assert.throws(() => planMarks(1), /不小于 2/);
  assert.throws(() => planMarks(0), /不小于 2/);
  assert.throws(() => planMarks(2.5), /整数/);
  assert.throws(() => planMarks(Number.NaN), /整数/);
  assert.throws(() => createPath({ scaleX: 0, scaleY: 5 }), /scaleX/);
  assert.throws(() => createPath({ scaleX: 6, scaleY: -2 }), /scaleY/);
  assert.throws(() => createPath({ scaleX: Number.POSITIVE_INFINITY, scaleY: 5 }), /正数/);
  assert.throws(() => pointAtArc(createPath(DEFAULT_VIEW), Number.NaN), /弧长/);
});

test('N=2 时只有两端，且精确锚定原点与终点', () => {
  const { marks } = planMarks(2, DEFAULT_VIEW);
  assert.equal(marks.length, 2);
  assert.equal(marks[0].atStart, true);
  assert.equal(marks[0].x, DEFAULT_VIEW.originX);
  assert.equal(marks[0].y, DEFAULT_VIEW.originY);
  assert.equal(marks[1].atEnd, true);
  assert.ok(Math.abs(marks[1].x - (DEFAULT_VIEW.originX + 32 * 6)) < EPS);
  assert.ok(Math.abs(marks[1].y - (DEFAULT_VIEW.originY + 32 * 5)) < EPS);
  // 两端间距即整条屏幕路径长度
  assert.ok(Math.abs(marks[1].arc - 352) < EPS);
});

test('默认视图下 24 与 37 个标记都包含精确两端', () => {
  for (const n of [24, 37]) {
    const { marks, step } = planMarks(n, DEFAULT_VIEW);
    assert.equal(marks.length, n);
    assert.equal(marks[0].x, 110);
    assert.equal(marks[0].y, 96);
    assert.ok(Math.abs(marks[n - 1].x - 302) < EPS, `N=${n} 终点 x`);
    assert.ok(Math.abs(marks[n - 1].y - 256) < EPS, `N=${n} 终点 y`);
    assert.ok(step > 0);
    // 每个标记都带合法的解析方向角
    for (const m of marks) {
      assert.ok([0, 45, 90].includes(m.tickAngleDeg), `标记 ${m.index} 方向角 ${m.tickAngleDeg}`);
    }
  }
});

test('所有正常/边界工况下相邻标记沿屏幕弧长等距（含跨越拐角的相邻对）', () => {
  const cases = [
    { n: 2, view: DEFAULT_VIEW },
    { n: 3, view: DEFAULT_VIEW },
    { n: 5, view: { originX: 100, originY: 100, scaleX: 1, scaleY: 1 } },
    { n: 7, view: { originX: 110, originY: 96, scaleX: 10, scaleY: 2 } },
    { n: 12, view: DEFAULT_VIEW },
    { n: 24, view: DEFAULT_VIEW },
    { n: 37, view: DEFAULT_VIEW },
    { n: 64, view: { originX: 0, originY: 0, scaleX: 2, scaleY: 12 } },
    { n: 37, view: { originX: 120, originY: 80, scaleX: 0.5, scaleY: 0.25 } },
    { n: 37, view: { originX: 0, originY: 0, scaleX: 1000, scaleY: 1000 } },
  ];
  for (const { n, view } of cases) {
    const { path, step, marks } = planMarks(n, view);
    for (let i = 1; i < n; i += 1) {
      const delta = marks[i].arc - marks[i - 1].arc;
      assert.ok(
        Math.abs(delta - step) < 1e-8 * Math.max(1, step),
        `N=${n} sx=${view.scaleX} sy=${view.scaleY} 标记 ${i - 1}→${i} 弧距 ${delta} != 间距 ${step}`,
      );
    }
    // 用屏幕坐标反推弧长，确认位置确实落在缩放后的路径上
    for (const m of marks) {
      let reconstructed;
      if (m.y === path.originY && m.x <= path.originX + path.horizontalLength + EPS) {
        reconstructed = m.x - path.originX;
      } else {
        reconstructed = path.horizontalLength + (m.y - path.originY);
      }
      assert.ok(Math.abs(reconstructed - m.arc) < 1e-7,
        `标记 ${m.index} 坐标反推弧长 ${reconstructed} != ${m.arc}`);
    }
  }
});

test('planMarks 与独立参考实现的位置差远小于 0.1 CSS px', () => {
  const matrix = [
    [2, DEFAULT_VIEW], [3, DEFAULT_VIEW], [4, { originX: 110, originY: 96, scaleX: 6, scaleY: 5 }],
    [7, { originX: 110, originY: 96, scaleX: 10, scaleY: 2 }],
    [12, DEFAULT_VIEW], [24, DEFAULT_VIEW], [37, DEFAULT_VIEW],
    [37, { originX: 40, originY: 30, scaleX: 2, scaleY: 12 }],
    [37, { originX: 0, originY: 0, scaleX: 0.001, scaleY: 0.001 }],
    [64, { originX: 700, originY: 520, scaleX: 12, scaleY: 2 }],
  ];
  let maxErr = 0;
  for (const [n, view] of matrix) {
    const { marks } = planMarks(n, view);
    const ref = referenceMarkPositions(n, view);
    assert.equal(marks.length, ref.length);
    for (let i = 0; i < n; i += 1) {
      const err = Math.hypot(marks[i].x - ref[i].x, marks[i].y - ref[i].y);
      maxErr = Math.max(maxErr, err);
      assert.ok(err < 1e-9, `N=${n} i=${i} 位置误差 ${err}`);
    }
    // 即使把坐标截断到 4 位小数（SVG transform 常见写法），误差仍 <= 0.1px
    for (const m of marks) {
      const rx = Number(m.x.toFixed(4));
      const ry = Number(m.y.toFixed(4));
      assert.ok(Math.hypot(rx - m.x, ry - m.y) <= 0.000051);
    }
  }
  assert.ok(maxErr < 0.1, `最大位置误差 ${maxErr} 必须 <= 0.1 CSS px`);
  console.log(`[geometry] 交叉校验最大位置误差 = ${maxErr.toExponential(3)} CSS px（阈值 0.1）`);
});

test('拐角两侧按放大后的距离计算：标记恰好落在拐角的工况', () => {
  // sx=10, sy=2：水平段 320px，竖直段 64px，总长 384；N=7 → 间距 64
  const view = { originX: 110, originY: 96, scaleX: 10, scaleY: 2 };
  const { marks } = planMarks(7, view);
  assert.equal(marks[5].atCorner, true);
  assert.ok(Math.abs(marks[5].x - 430) < EPS); // 110 + 32*10
  assert.ok(Math.abs(marks[5].y - 96) < EPS);
  assert.equal(marks[4].segment, 'horizontal');
  assert.ok(Math.abs(marks[4].x - 366) < EPS);   // 110 + 256
  assert.equal(marks[6].atEnd, true);
  assert.ok(Math.abs(marks[6].x - 430) < EPS);
  assert.ok(Math.abs(marks[6].y - 160) < EPS);   // 96 + 32*2

  // 默认倍率下 N=12 → 间距 32，第 6 个标记正好在拐角 (302,96)
  const corner12 = planMarks(12, DEFAULT_VIEW).marks;
  assert.equal(corner12[6].atCorner, true);
  assert.ok(Math.abs(corner12[6].x - 302) < EPS);
  assert.ok(Math.abs(corner12[6].y - 96) < EPS);
});

test('横纵倍率独立：拐角之后的距离只按 scaleY 折算模型坐标', () => {
  // sx=3（水平段 96），sy=9（竖直段 288）；N=3 间距 192
  // 中间标记弧长 192：越过拐角 96，竖直局部 96px → 模型 y = 96/9 ≈ 10.6667
  const view = { originX: 110, originY: 96, scaleX: 3, scaleY: 9 };
  const m = planMarks(3, view).marks[1];
  assert.equal(m.segment, 'vertical');
  assert.ok(Math.abs(m.x - 206) < EPS);          // 110 + 32*3
  assert.ok(Math.abs(m.y - 192) < EPS);          // 96 + 96
  assert.ok(Math.abs(m.modelY - 32 / 3) < 1e-10);
  assert.equal(m.modelX, 32);
});

test('极端小倍率下仍有限且等距（边界）', () => {
  const view = { originX: 0, originY: 0, scaleX: 0.001, scaleY: 0.001 };
  const { path, marks } = planMarks(37, view);
  assert.ok(Math.abs(path.totalLength - 0.064) < 1e-12);
  for (const m of marks) {
    assert.ok(Number.isFinite(m.x) && Number.isFinite(m.y));
    assert.ok(m.x >= 0 && m.y >= 0);
  }
  assert.ok(Math.abs(marks[36].y - 0.032) < 1e-12);
});

test('既有几何采样：返回完整结果、确定性校验和，拐角采样跨两侧得到混合切线', () => {
  const { path, marks } = planMarks(24, DEFAULT_VIEW);
  const horizontal = marks[1]; // 远离拐角
  const s1 = sampleMarkGeometry(horizontal, path);
  const s2 = sampleMarkGeometry(horizontal, path);
  assert.equal(s1.sampleCount, SAMPLE_ITERATIONS);
  assert.equal(s1.checksum, s2.checksum); // 纯函数确定性
  assert.ok(Number.isInteger(s1.checksum));
  assert.ok(Math.abs(s1.sampledTangentDeg - 0) < 1e-9);

  const corner = planMarks(7, { originX: 110, originY: 96, scaleX: 10, scaleY: 2 }).marks[5];
  const sc = sampleMarkGeometry(corner, createPath({ originX: 110, originY: 96, scaleX: 10, scaleY: 2 }));
  // 对称窗口在拐角两侧各采一半弧长样本 → 切线方向平均为 45°
  assert.ok(Math.abs(sc.sampledTangentDeg - 45) < 1e-6, `拐角采样切线 ${sc.sampledTangentDeg}`);
});

test('分批采样器（协作调度使用）与一次性同步采样结果逐位一致，且批次推进正确', () => {
  const { path, marks } = planMarks(24, DEFAULT_VIEW);
  const plan = marks[7];
  const sync = sampleMarkGeometry(plan, path, 5000);

  const sampler = createMarkSampler(plan, path, 5000);
  assert.equal(sampler.done, false);
  let batches = 0;
  while (!sampler.done) {
    const before = sampler.state.k;
    const k = sampler.runBatch(377); // 故意用不整除的批次大小
    assert.equal(k - before, Math.min(377, 5000 - before));
    batches += 1;
  }
  assert.ok(batches > 10, `应被切成多个批次，实际 ${batches}`);
  const batched = sampler.finish();
  assert.equal(batched.checksum, sync.checksum);
  assert.equal(batched.sampleCount, sync.sampleCount);
  assert.ok(Math.abs(batched.sampledTangentDeg - sync.sampledTangentDeg) < 1e-12);
  assert.ok(Math.abs(batched.centroid.x - sync.centroid.x) < 1e-12);
  assert.ok(Math.abs(batched.centroid.y - sync.centroid.y) < 1e-12);
});

test('标定：打印单标记采样耗时（约 4ms 的成本模型，供核验，不做机器相关断言）', () => {
  const { path, marks } = planMarks(24, DEFAULT_VIEW);
  // 预热一次
  sampleMarkGeometry(marks[0], path);
  const t0 = performance.now();
  const rounds = 12;
  let sink = 0;
  for (let i = 0; i < rounds; i += 1) {
    sink += sampleMarkGeometry(marks[i % marks.length], path).checksum;
  }
  const avg = (performance.now() - t0) / rounds;
  assert.ok(Number.isFinite(sink));
  console.log(`[calibrate] SAMPLE_ITERATIONS=${SAMPLE_ITERATIONS}，单标记采样平均 ${avg.toFixed(2)} ms（题面基线约 4ms）`);
});
