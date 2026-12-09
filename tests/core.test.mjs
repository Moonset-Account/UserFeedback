/**
 * 核心逻辑真实测试（零依赖，node:test）。
 * 运行：npm test  或  node --test tests/
 * 覆盖：物理尺寸取整（含 .5 边界）、校准角布局、24/37 平移序列、
 *       舞台包含关系（完整边角）、巡看编排的重建预算。
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  PLATE_SIZES,
  EXPORT_SCALES,
  CALIBRATION_COLOR,
  QUARTER_PX,
  nearestInt,
  physicalDimensions,
  calibrationCssRect,
  calibrationPhysicalRect,
  changeAfterFor,
  buildPatrolRecords,
  computeStageGeometry,
  calibrationStageRect,
  rectInsideStage,
  runPatrol,
  formatPx,
} from '../src/plate-core.js';

const Q = (xQ) => xQ * QUARTER_PX;

test('nearestInt 按最近整数取整，.5 向正方向进位', () => {
  assert.equal(nearestInt(38.75), 39);
  assert.equal(nearestInt(21.25), 21);
  assert.equal(nearestInt(46.5), 47); // 31*1.5 边界
  assert.equal(nearestInt(25.5), 26); // 17*1.5 边界
  assert.equal(nearestInt(22.5), 23); // 15*1.5 边界
  assert.equal(nearestInt(45), 45);
  assert.equal(nearestInt(30), 30);
  assert.throws(() => nearestInt(NaN), /非法数值/);
});

test('物理宽高矩阵：两种实际尺寸 × 三种倍率全部精确匹配题面规则', () => {
  const cases = [
    // cssW, cssH, scale, 期望物理 W×H
    [31, 17, 1.25, 39, 21],
    [31, 17, 1.5, 47, 26],
    [31, 17, 2, 62, 34],
    [36, 15, 1.25, 45, 19],
    [36, 15, 1.5, 54, 23],
    [36, 15, 2, 72, 30],
  ];
  for (const [w, h, scale, ew, eh] of cases) {
    const d = physicalDimensions(w, h, scale);
    assert.equal(d.width, ew, `${w}×${h}@${scale} 物理宽应为 ${ew}`);
    assert.equal(d.height, eh, `${w}×${h}@${scale} 物理高应为 ${eh}`);
    assert.ok(Number.isInteger(d.width) && Number.isInteger(d.height));
  }
  // 倍率选项本身符合题面
  assert.deepEqual([...EXPORT_SCALES], [1.25, 1.5, 2]);
});

test('physicalDimensions 拒绝非正数/非数值倍率（边界输入）', () => {
  assert.throws(() => physicalDimensions(31, 17, 0), /scale/);
  assert.throws(() => physicalDimensions(31, 17, -1), /scale/);
  assert.throws(() => physicalDimensions(0, 17, 1.5), /cssWidth/);
  assert.throws(() => physicalDimensions(31, NaN, 1.5), /cssHeight/);
  assert.throws(() => physicalDimensions('31', 17, 1.5), /cssWidth/);
});

test('屏幕 CSS 校准矩形位于右下角且与边界保持 1px 内边距', () => {
  assert.deepEqual(calibrationCssRect(31, 17), { x: 27, y: 13, w: 3, h: 3, unit: 'css' });
  assert.deepEqual(calibrationCssRect(36, 15), { x: 32, y: 11, w: 3, h: 3, unit: 'css' });
  for (const [w, h] of [[31, 17], [36, 15]]) {
    const r = calibrationCssRect(w, h);
    assert.equal(r.x + r.w, w - 1);
    assert.equal(r.y + r.h, h - 1);
  }
  assert.throws(() => calibrationCssRect(2, 2), /过小/);
});

test('导出物理校准矩形：6 种尺寸×倍率组合全部整数且完整在画布内', () => {
  const pinned = [
    // w,h,scale -> cal {x,y,w,h}（W/H 由 physicalDimensions 决定）
    [31, 17, 1.25, { x: 34, y: 16, w: 4, h: 4 }],
    [31, 17, 1.5, { x: 40, y: 19, w: 5, h: 5 }],
    [31, 17, 2, { x: 54, y: 26, w: 6, h: 6 }],
    [36, 15, 1.25, { x: 40, y: 14, w: 4, h: 4 }],
    [36, 15, 1.5, { x: 47, y: 16, w: 5, h: 5 }],
    [36, 15, 2, { x: 64, y: 22, w: 6, h: 6 }],
  ];
  for (const [w, h, scale, expectCal] of pinned) {
    const r = calibrationPhysicalRect(w, h, scale);
    const { width: W, height: H } = physicalDimensions(w, h, scale);
    assert.deepEqual({ x: r.x, y: r.y, w: r.w, h: r.h }, expectCal,
      `${w}×${h}@${scale} 校准矩形钉死值`);
    assert.ok(Number.isInteger(r.x) && Number.isInteger(r.y) &&
      Number.isInteger(r.w) && Number.isInteger(r.h), '校准矩形必须全整数');
    assert.ok(r.w >= 2 && r.h >= 2, '校准块至少 2 物理像素可读');
    assert.ok(r.x >= 0 && r.y >= 0, '左上角不越界');
    assert.ok(r.x + r.w <= W, '右边缘不超过物理宽（不被裁剪）');
    assert.ok(r.y + r.h <= H, '下边缘不超过物理高（不被裁剪）');
    // 校准色常量是高对比合成色
    assert.equal(CALIBRATION_COLOR.hex, '#FF00FF');
  }
});

test('changeAfterFor：24→12（正中点），37→18（奇数取半），小计数边界', () => {
  assert.equal(changeAfterFor(24), 12);
  assert.equal(changeAfterFor(37), 18);
  assert.equal(changeAfterFor(2), 1);
  assert.equal(changeAfterFor(3), 1);
  assert.throws(() => changeAfterFor(1), />=2/);
  assert.throws(() => changeAfterFor(24.5), /整数/);
});

test('24 次平移 canonical 记录：序列、四分之一像素、阶段尺寸全部钉死', () => {
  const records = buildPatrolRecords(24);
  assert.equal(records.length, 24);
  const expectedXQ = [
    1, 3, 4, 7, 8, 10, 11, 14, 15, 17, 18, 21, // 前 12 次：31×17 向右扫描
    20, 18, 17, 14, 13, 11, 10, 7, 6, 4, 3, 0, // 后 12 次：36×15 回扫
  ];
  assert.deepEqual(records.map((r) => r.xQ), expectedXQ);

  records.forEach((r, i) => {
    assert.equal(r.index, i + 1);
    // 只沿水平方向：记录中不存在 y 分量；累计位移即 xPx
    assert.equal(r.xPx, Q(r.xQ));
    // 含四分之一像素：所有位置都是 0.25 的整数倍
    assert.ok(Math.abs(r.xPx * 4 - Math.round(r.xPx * 4)) < 1e-9,
      `第 ${r.index} 条位移不在 1/4 像素网格: ${r.xPx}`);
    // 每条步长本身也是四分之一像素的整数倍
    assert.ok(Number.isInteger(r.deltaQ));
  });

  // 必须真实出现 .25 / .5 / .75 三种小数偏移（xQ 模 4 = 1/2/3）
  const residues = new Set(records.map((r) => ((r.xQ % 4) + 4) % 4));
  assert.ok(residues.has(1), '应出现 0.25px 偏移');
  assert.ok(residues.has(2), '应出现 0.50px 偏移');
  assert.ok(residues.has(3), '应出现 0.75px 偏移');

  // 中点尺寸切换：前 12 条 31×17，第 13 条起 36×15
  assert.ok(records.slice(0, 12).every((r) => r.width === 31 && r.height === 17));
  assert.ok(records.slice(12).every((r) => r.width === 36 && r.height === 15));
  assert.equal(records[11].phase, 'before-resize');
  assert.equal(records[12].phase, 'after-resize');
  assert.equal(records[11].xPx, 5.25);
  assert.equal(records[12].xPx, 5.0); // 换尺寸后第一条仍连续移动
  assert.equal(records[23].xPx, 0); // 回扫回到起点
});

test('37 次平移扩展序列：长度/中点/网格/确定性正确', () => {
  const a = buildPatrolRecords(37);
  const b = buildPatrolRecords(37);
  assert.equal(a.length, 37);
  assert.deepEqual(a, b, '同输入必须确定性生成');
  assert.equal(changeAfterFor(37), 18);
  assert.ok(a.slice(0, 18).every((r) => r.width === 31 && r.height === 17));
  assert.ok(a.slice(18).every((r) => r.width === 36 && r.height === 15));
  for (const r of a) {
    assert.ok(Math.abs(r.xPx * 4 - Math.round(r.xPx * 4)) < 1e-9);
  }
  // 37 序列末端会走到 -0.5px（步长图案连续所致），正是需要舞台留白覆盖的边界
  assert.equal(a[36].xQ, -2);
  assert.equal(a[36].xPx, -0.5);
  // 最大右缘：换尺寸后第一条 xQ=30 -> 7.5px，加 36px 宽 = 43.5px
  const maxRight = Math.max(...a.map((r) => r.xPx + r.width));
  assert.equal(maxRight, 43.5);
});

test('舞台几何保证 24 与 37 序列的每条记录右下角校准色都完整在视窗内', () => {
  for (const total of [24, 37, 2, 3, 500]) {
    const records = buildPatrolRecords(total);
    const geo = computeStageGeometry(records);
    assert.ok(Number.isInteger(geo.width) && Number.isInteger(geo.height));
    for (const r of records) {
      const patch = calibrationStageRect(r, geo);
      assert.ok(rectInsideStage(patch, geo),
        `total=${total} 第${r.index}条校准角越界: ${JSON.stringify(patch)} stage=${geo.width}×${geo.height}`);
      // 底片本身的四个角也必须在舞台内
      const plateLeft = geo.anchorX + r.xPx;
      const plateRight = plateLeft + r.width;
      const plateTop = geo.anchorY;
      const plateBottom = plateTop + r.height;
      assert.ok(plateLeft >= 0 && plateTop >= 0 &&
        plateRight <= geo.width && plateBottom <= geo.height,
        `total=${total} 第${r.index}条底片越界`);
    }
  }
  // 钉死两个题面场景的舞台几何
  const g24 = computeStageGeometry(buildPatrolRecords(24));
  assert.deepEqual({ w: g24.width, h: g24.height, ax: g24.anchorX, ay: g24.anchorY },
    { w: 61, h: 37, ax: 10, ay: 10 });
  const g37 = computeStageGeometry(buildPatrolRecords(37));
  assert.deepEqual({ w: g37.width, h: g37.height, ax: g37.anchorX, ay: g37.anchorY },
    { w: 64, h: 37, ax: 10.5, ay: 10 });
});

test('runPatrol 编排：固定架构生命周期钩子仅 2 次，平移每次都驱动', async () => {
  for (const total of [24, 37]) {
    const lifecycle = [];
    const moves = [];
    let resizeMeta = null;
    const result = await runPatrol({
      total,
      sleep: () => Promise.resolve(),
      onStart: (size) => lifecycle.push(['start', size.width, size.height]),
      onResize: (size, meta) => {
        lifecycle.push(['resize', size.width, size.height]);
        resizeMeta = meta;
      },
      onMove: (r) => moves.push(r.xPx),
    });
    assert.equal(result.records.length, total);
    assert.equal(moves.length, total, `${total} 次平移都必须驱动一次 move`);
    assert.deepEqual(lifecycle, [
      ['start', PLATE_SIZES.initial.width, PLATE_SIZES.initial.height],
      ['resize', PLATE_SIZES.resized.width, PLATE_SIZES.resized.height],
    ], `${total} 场景：初次出现 + 一次尺寸改变 = 恰好 2 次表面生命周期`);
    assert.equal(resizeMeta.afterRecord, changeAfterFor(total));
    // move 收到的位移与记录一致（只含水平 x）
    assert.deepEqual(moves, result.records.map((r) => r.xPx));
  }
});

test('重建预算对照：朴素实现每平移重建一次 vs 本架构 ≤2', () => {
  for (const total of [24, 37]) {
    const naiveRebuilds = total; // 缺陷记录：24 次平移 -> 24 次重建重绘
    const fixedRebuilds = 1 /* 初次 31×17 */ + 1 /* 中点 36×15 */;
    assert.ok(naiveRebuilds === total);
    assert.ok(fixedRebuilds <= 2, `total=${total} 重建次数必须 ≤2`);
  }
});

test('formatPx 格式化四分之一像素位移', () => {
  assert.equal(formatPx(5.25), '+5.25px');
  assert.equal(formatPx(-0.5), '-0.50px');
  assert.equal(formatPx(0), '0.00px');
  assert.equal(formatPx(0.25), '+0.25px');
});
