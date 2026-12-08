/**
 * 共享测试套件：Node 入口（tests/run-node.mjs）与浏览器自测（src/app.js）
 * 都注册并运行这同一套断言，保证“命令行核验”和“浏览器核验”针对同一逻辑。
 *
 * 画面 oracle = src/scene.js 的软件栅格化缓冲（确定性 source-over），
 * 读取路径 = createBufferReader + createCountingReader，
 * 因此本套件验证的是：规划、矩形映射、计数口径、顺序回填、预算判定、基线对比。
 * 浏览器中另有 src/browser-checks.js 用真实 Canvas 2D getImageData 做独立核验。
 */

import {
  sampleColors,
  planReadRects,
  createCountingReader,
  checkBudget,
  groupClickBands,
  sampleWholeCanvas,
  samplePerClick,
  resultsEqual,
} from '../src/sampler.js';
import {
  LAYERS,
  SIZE,
  rasterizeScene,
  pixelAtBuffer,
  createBufferReader,
} from '../src/scene.js';
import {
  SCENARIO_A,
  SCENARIO_B,
  CASE_EMPTY,
  CASE_CORNERS,
  CASE_ALL_DUPLICATE,
  CASE_ROW_12,
  CASE_BLOCK_2X2,
  buildCapExactCase,
  buildCapAreaOverCase,
  CASE_CALLS_OVER,
  CASE_REVERSED_A,
} from '../src/fixtures.js';

export function registerSuite(h) {
  const { test, assert } = h;

  // 整个套件共用一幅确定性 256×256 参照画面。
  const frame = rasterizeScene(LAYERS, SIZE);
  const oraclePixel = (x, y) => pixelAtBuffer(frame, x, y, SIZE);
  const freshReader = () => createCountingReader(createBufferReader(frame, SIZE));

  /** 通用：对一个规定用例做端到端断言。 */
  function assertCaseEndToEnd(sc, { checkBudgetState = true } = {}) {
    const reader = freshReader();
    const out = sampleColors(sc.coords, reader);
    const bands = groupClickBands(sc.coords);

    assert.equal(sc.coords.length, sc.expected.clicks, `${sc.id}: 坐标总数`);
    assert.equal(bands.length, sc.expected.bands, `${sc.id}: 扫描带数`);
    assert.equal(out.calls, sc.expected.calls, `${sc.id}: 回读调用次数`);
    assert.equal(out.area, sc.expected.area, `${sc.id}: 回读面积`);
    assert.equal(reader.callCount, out.calls, `${sc.id}: 计数包装器调用数一致`);
    assert.equal(reader.area, out.area, `${sc.id}: 计数包装器面积一致`);
    assert.equal(out.results.length, sc.coords.length, `${sc.id}: 返回结果数=点击数`);

    if (checkBudgetState) {
      const budget = checkBudget(out);
      assert.ok(
        budget.ok,
        `${sc.id}: 预算应通过（calls=${out.calls}<=8, area=${out.area}<=96）`
      );
    }

    // 每个回读矩形都必须落在画布内，且尺寸为正。
    for (const r of out.rects) {
      assert.ok(r.w > 0 && r.h > 0, `${sc.id}: 矩形尺寸为正`);
      assert.ok(r.x >= 0 && r.y >= 0, `${sc.id}: 矩形起点非负`);
      assert.ok(r.x + r.w <= SIZE && r.y + r.h <= SIZE, `${sc.id}: 矩形不越界`);
    }

    // 逐点 RGBA 与参照画面一致，且按点击顺序回填坐标。
    for (let i = 0; i < sc.coords.length; i += 1) {
      const c = sc.coords[i];
      const got = out.results[i];
      assert.equal(got.index, i, `${sc.id} #${i}: 结果序号`);
      assert.equal(got.x, c.x, `${sc.id} #${i}: x 保持点击顺序`);
      assert.equal(got.y, c.y, `${sc.id} #${i}: y 保持点击顺序`);
      assert.deepEqual(
        [got.r, got.g, got.b, got.a],
        oraclePixel(c.x, c.y),
        `${sc.id} #${i} 坐标(${c.x},${c.y}) RGBA 与画面逐点一致`
      );
    }

    // 重复坐标：每次点击返回的 RGBA 必须彼此相同。
    const firstIndexByKey = new Map();
    out.results.forEach((r, i) => {
      const key = `${r.x},${r.y}`;
      if (firstIndexByKey.has(key)) {
        const prev = out.results[firstIndexByKey.get(key)];
        assert.deepEqual(
          [r.r, r.g, r.b, r.a],
          [prev.r, prev.g, prev.b, prev.a],
          `${sc.id}: 重复点 (${r.x},${r.y}) 两次读取一致`
        );
      } else {
        firstIndexByKey.set(key, i);
      }
    });

    // 题面结构：规定结构批次的每条带都含重复点与相邻点。
    if (sc.requiresBandStructure) {
      for (const band of bands) {
        assert.ok(
          band.hasDuplicate,
          `${sc.id}: 带 y=${band.y} x=${band.xStart}..${band.xEnd} 含重复点`
        );
        assert.ok(
          band.hasAdjacent,
          `${sc.id}: 带 y=${band.y} x=${band.xStart}..${band.xEnd} 含相邻点`
        );
      }
    }

    return { out, bands, reader };
  }

  /* ---------------- 场景与边界端到端 ---------------- */

  test('场景 A（32 点 / 8 带）：8 次调用、24 像素面积，逐点一致且保序', () => {
    const { out } = assertCaseEndToEnd(SCENARIO_A);
    // 显式锁定题面上限与实际值，防止夹具/算法悄悄漂移。
    assert.equal(out.calls, 8);
    assert.equal(out.area, 24);
    assert.ok(out.area <= 96 && out.calls <= 8);
  });

  test('场景 B（45 点 / 错开 8 带）：8 次调用、37 像素面积，两项上限同时成立', () => {
    const { out } = assertCaseEndToEnd(SCENARIO_B);
    assert.equal(out.calls, 8);
    assert.equal(out.area, 37);
    const budget = checkBudget(out);
    assert.ok(budget.withinCalls && budget.withinArea);
  });

  test('边界：空批次返回空结果且零回读', () => {
    const { out } = assertCaseEndToEnd(CASE_EMPTY);
    assert.deepEqual(out.results, []);
    assert.equal(out.rects.length, 0);
    const budget = checkBudget(out);
    assert.ok(budget.ok);
  });

  test('边界：画布角点 (0,0)/(255,255) 的 1×1 读取不越界且颜色正确', () => {
    const { out } = assertCaseEndToEnd(CASE_CORNERS);
    assert.deepEqual(out.rects, [
      { x: 0, y: 0, w: 1, h: 1 },
      { x: 255, y: 255, w: 1, h: 1 },
    ]);
  });

  test('边界：32 次重复同一点只回读 1 次、面积 1，32 条结果完全相同', () => {
    const { out } = assertCaseEndToEnd(CASE_ALL_DUPLICATE);
    assert.equal(out.calls, 1);
    assert.equal(out.area, 1);
    const first = out.results[0];
    for (const r of out.results) {
      assert.deepEqual([r.r, r.g, r.b, r.a], [first.r, first.g, first.b, first.a]);
    }
  });

  test('边界：单条 12 列连续带合并为 1 个 1×12 矩形', () => {
    const { out } = assertCaseEndToEnd(CASE_ROW_12);
    assert.deepEqual(out.rects, [{ x: 158, y: 64, w: 12, h: 1 }]);
  });

  test('边界：2×2 邻接方块纵向合并为 1 个 2×2 矩形（面积仍为 4）', () => {
    const { out } = assertCaseEndToEnd(CASE_BLOCK_2X2);
    assert.deepEqual(out.rects, [{ x: 100, y: 100, w: 2, h: 2 }]);
    assert.equal(out.area, 4);
  });

  test('边界（上限等值）：8 带 × 12 列 => 8 次调用 / 96 像素，<= 判定通过', () => {
    const capExact = buildCapExactCase();
    const { out } = assertCaseEndToEnd(capExact);
    assert.equal(out.calls, 8);
    assert.equal(out.area, 96);
    const budget = checkBudget(out);
    assert.ok(budget.ok, '等值边界必须通过（题面是“最多”）');
  });

  test('边界（面积越界）：8×13 => 面积 104，预算判定明确失败于面积项', () => {
    const overArea = buildCapAreaOverCase();
    const reader = freshReader();
    const out = sampleColors(overArea.coords, reader);
    assert.equal(out.calls, 8);
    assert.equal(out.area, 104);
    const budget = checkBudget(out);
    assert.ok(budget.withinCalls);
    assert.ok(!budget.withinArea);
    assert.ok(!budget.ok);
  });

  test('边界（调用越界）：9 个单点 => 9 次调用，预算判定明确失败于调用项', () => {
    const reader = freshReader();
    const out = sampleColors(CASE_CALLS_OVER.coords, reader);
    assert.equal(out.calls, 9);
    assert.equal(out.area, 9);
    const budget = checkBudget(out);
    assert.ok(!budget.withinCalls);
    assert.ok(budget.withinArea);
    assert.ok(!budget.ok);
  });

  test('顺序：场景 A 反转点击序列后，结果按反转顺序逐点回填且指标不变', () => {
    const reversed = CASE_REVERSED_A;
    const reader = freshReader();
    const out = sampleColors(reversed.coords, reader);
    assert.equal(out.calls, 8);
    assert.equal(out.area, 24);
    for (let i = 0; i < reversed.coords.length; i += 1) {
      const c = reversed.coords[i];
      const got = out.results[i];
      assert.equal(got.x, c.x);
      assert.equal(got.y, c.y);
      assert.deepEqual([got.r, got.g, got.b, got.a], oraclePixel(c.x, c.y));
    }
    // 反转批次的第 0 个结果应等于原 A 的最后一个点击 (57,232)。
    assert.deepEqual(
      [out.results[0].r, out.results[0].g, out.results[0].b, out.results[0].a],
      oraclePixel(57, 232)
    );
  });

  /* ---------------- 规划器单元测试 ---------------- */

  test('规划器：相邻 x 合并、重复去重、不同行拆分', () => {
    const plan = planReadRects([
      { x: 10, y: 20 },
      { x: 11, y: 20 },
      { x: 11, y: 20 },
      { x: 12, y: 20 },
      { x: 40, y: 20 },
      { x: 10, y: 21 },
      { x: 11, y: 21 },
    ]);
    assert.deepEqual(plan.rects, [
      { x: 10, y: 20, w: 3, h: 1 },
      { x: 40, y: 20, w: 1, h: 1 },
      { x: 10, y: 21, w: 2, h: 1 },
    ]);
  });

  test('规划器：非法坐标（非整数 / 越界 / 空值）抛出带序号的 RangeError', () => {
    assert.throws(() => planReadRects([{ x: 1, y: 2 }, { x: 256, y: 0 }]), /#1/);
    assert.throws(() => planReadRects([{ x: -1, y: 0 }]), /超出/);
    assert.throws(() => planReadRects([{ x: 1.5, y: 0 }]), /整数/);
    assert.throws(() => planReadRects(null), /数组/);
    assert.throws(() => sampleColors([], null), /reader/);
  });

  test('计数 reader：只统计包装后的调用，面积按 w*h 累计', () => {
    const counter = createCountingReader(createBufferReader(frame));
    counter.getImageData(1, 2, 3, 4);
    counter.getImageData(0, 0, 1, 1);
    assert.equal(counter.callCount, 2);
    assert.equal(counter.area, 13);
    assert.deepEqual(counter.calls[0], { x: 1, y: 2, w: 3, h: 4, area: 12 });
  });

  /* ---------------- 画层 / oracle  sanity ---------------- */

  test('场景画面：256×256 缓冲与不透明底色/边缘手工混合值正确', () => {
    assert.equal(frame.length, SIZE * SIZE * 4);
    // (0,0) 只命中全幅不透明纸面。
    assert.deepEqual(oraclePixel(0, 0), [237, 233, 224, 255]);
    // A1 带 y=48：x=95 落在不透明靛蓝衬板 panel-blue 内（x[10,114), y[10,80)）。
    assert.deepEqual(oraclePixel(95, 48), [64, 96, 150, 255]);
    // x=96/97 进入 P1 朱红半透明层（a=120）叠在靛蓝衬板上：
    // r=round((214*120+64*135)/255)=135
    // g=round((64*120+96*135)/255)=81
    // b=round((58*120+150*135)/255)=107
    assert.deepEqual(oraclePixel(96, 48), [135, 81, 107, 255]);
    assert.deepEqual(oraclePixel(97, 48), [135, 81, 107, 255]);
    // 边缘两侧颜色必须不同（确实采到了“画层边缘”）。
    const left = oraclePixel(95, 48);
    const edge = oraclePixel(96, 48);
    assert.ok(
      left.some((v, k) => v !== edge[k]),
      'P1 左缘两侧 RGBA 应发生变化'
    );
    // 每条规定带的游程上都至少存在一次相邻像素颜色跳变（边缘证据）。
    for (const sc of [SCENARIO_A, SCENARIO_B]) {
      const bands = groupClickBands(sc.coords);
      for (const band of bands) {
        let changed = false;
        for (let x = band.xStart; x < band.xEnd; x += 1) {
          const p1 = oraclePixel(x, band.y);
          const p2 = oraclePixel(x + 1, band.y);
          if (p1.some((v, k) => v !== p2[k])) {
            changed = true;
            break;
          }
        }
        assert.ok(
          changed,
          `${sc.id} 带 y=${band.y} x=${band.xStart}..${band.xEnd} 横跨真实画层边缘`
        );
      }
    }
  });

  test('画层定义：所有矩形都在 256×256 画布内且颜色通道合法', () => {
    for (const l of LAYERS) {
      assert.ok(l.x >= 0 && l.y >= 0, `${l.id} 起点非负`);
      assert.ok(l.x + l.w <= SIZE && l.y + l.h <= SIZE, `${l.id} 不越界`);
      for (const ch of ['r', 'g', 'b', 'a']) {
        assert.ok(Number.isInteger(l.color[ch]) && l.color[ch] >= 0 && l.color[ch] <= 255,
          `${l.id} 通道 ${ch} 合法`);
      }
    }
  });

  /* ---------------- 基线对比（题面反例 vs 本方案） ---------------- */

  test('基线对比：整画布读法 1 次 / 65536 像素但结果正确；逐点读法 N 次 / N 像素', () => {
    for (const sc of [SCENARIO_A, SCENARIO_B]) {
      const wholeReader = freshReader();
      const whole = sampleWholeCanvas(sc.coords, wholeReader);
      assert.equal(whole.calls, 1);
      assert.equal(whole.area, SIZE * SIZE);
      assert.equal(wholeReader.callCount, 1);
      // 整画布基线结果同样与画面一致（说明问题在成本而非正确性）。
      for (let i = 0; i < sc.coords.length; i += 1) {
        const c = sc.coords[i];
        assert.deepEqual(
          [whole.results[i].r, whole.results[i].g, whole.results[i].b, whole.results[i].a],
          oraclePixel(c.x, c.y)
        );
      }

      const perReader = freshReader();
      const perClick = samplePerClick(sc.coords, perReader);
      assert.equal(perClick.calls, sc.coords.length);
      assert.equal(perClick.area, sc.coords.length);
      assert.ok(resultsEqual(perClick.results, whole.results), '逐点读法与整画布读法结果一致');

      const optReader = freshReader();
      const opt = sampleColors(sc.coords, optReader);
      assert.ok(opt.calls < perClick.calls, `${sc.id}: 分批调用少于逐点`);
      assert.ok(opt.area < perClick.area, `${sc.id}: 分批面积小于逐点`);
      assert.ok(opt.area < SIZE * SIZE, `${sc.id}: 远小于整画布 65536`);
      assert.ok(resultsEqual(opt.results, perClick.results), `${sc.id}: 优化方案与朴素读法逐点等价`);
    }
  });

  /* ---------------- 性能冒烟（宽松阈值，只防退化） ---------------- */

  test('性能冒烟：10000 个坐标的规划在 2000ms 内完成', () => {
    const coords = [];
    for (let i = 0; i < 10000; i += 1) {
      coords.push({ x: (i * 37) % SIZE, y: (i * 53) % SIZE });
    }
    const started = Date.now();
    const plan = planReadRects(coords);
    const elapsed = Date.now() - started;
    assert.ok(plan.rects.length > 0, '规划产出矩形');
    assert.ok(elapsed < 2000, `规划 10000 坐标耗时 ${elapsed}ms 超过宽松阈值 2000ms`);
  });
}
