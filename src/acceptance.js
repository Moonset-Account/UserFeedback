/**
 * 验收检查集合（正常 + 边界 + 性能回归）。
 * 同一份检查既被 Node 核心测试（mock 2D 上下文 + 光栅缓冲）执行，
 * 也被浏览器验收页（真实 Canvas2D + getImageData）执行，避免“测试与实现各说各话”。
 *
 * backend: { createCanvas(width, height): HTMLCanvasElement-like }
 */
import {
  VIEW_WIDTH,
  VIEW_HEIGHT,
  MAX_DRAW_CALLS,
  COLORS,
  valueToRow,
  renderWaveform,
  renderPerSample,
  auditPaintedPixels,
  createCallSpy,
  readPixelRGBA,
  hexToRgb,
} from './waveform.js';
import {
  scenarioStepA,
  scenarioStepB,
  scenarioStepBScrollFurther,
  flatModel,
  sameExtremaPair,
  singleNarrowReverseModel,
  boundaryAlignedPulseModel,
  domainEdgeModel,
  shortDataModel,
  emptyModel,
  worstCaseCrossingModel,
} from './scenarios.js';

function assert(cond, message) {
  if (!cond) throw new Error(message);
}

function rgbEquals(rgba, hex) {
  const [r, g, b] = hexToRgb(hex);
  return rgba[0] === r && rgba[1] === g && rgba[2] === b && rgba[3] === 255;
}

/** 在新画布上安装 spy 并运行修复渲染器。 */
function runFixed(backend, model, opts = {}) {
  const canvas = backend.createCanvas(VIEW_WIDTH, VIEW_HEIGHT);
  const ctx = canvas.getContext('2d');
  const spy = createCallSpy(ctx);
  const result = renderWaveform(ctx, model, opts);
  const audit = auditPaintedPixels(canvas, model, opts);
  return { canvas, ctx, spy, result, audit };
}

/** 在新画布上安装 spy 并运行旧的逐采样渲染器。 */
function runBaseline(backend, model, opts = {}) {
  const canvas = backend.createCanvas(VIEW_WIDTH, VIEW_HEIGHT);
  const ctx = canvas.getContext('2d');
  const spy = createCallSpy(ctx);
  const result = renderPerSample(ctx, model, opts);
  const audit = auditPaintedPixels(canvas, model, opts);
  return { canvas, ctx, spy, result, audit };
}

export function runAcceptanceChecks(backend) {
  /** @type {Array<{id:string,name:string,ok:boolean,detail:string}>} */
  const results = [];
  const check = (id, name, fn) => {
    const started = Date.now();
    try {
      const detail = fn() ?? '';
      results.push({ id, name, ok: true, detail: String(detail), ms: Date.now() - started });
    } catch (err) {
      results.push({
        id,
        name,
        ok: false,
        detail: err && err.stack ? err.stack.split('\n').slice(0, 4).join('\n') : String(err),
        ms: Date.now() - started,
      });
    }
  };

  /* ----------------------- 题面第一步：32 点/列 ----------------------- */

  const stepA = scenarioStepA();

  check('A1', '32 点/列：96 列分桶，峰/谷所在列与采样下标正确', () => {
    const cols = stepA.model.samplesPerColumn && (() => {
      // 直接通过渲染结果拿到分桶（renderWaveform 返回 columns）
      const canvas = backend.createCanvas(VIEW_WIDTH, VIEW_HEIGHT);
      return renderWaveform(canvas.getContext('2d'), stepA.model).columns;
    })();
    assert(cols.length === VIEW_WIDTH, `列数应为 96，实际 ${cols.length}`);
    assert(cols.every((c) => c.count === 32), '每列应含 32 个采样');
    const peakCol = cols[stepA.expected.peakViewColumn];
    const revCol = cols[stepA.expected.reverseViewColumn];
    assert(peakCol.maxIndex === stepA.meta.peakIndex,
      `峰列 ${stepA.expected.peakViewColumn} 的 maxIndex=${peakCol.maxIndex}，期望 ${stepA.meta.peakIndex}`);
    assert(revCol.minIndex === stepA.meta.reverseIndex,
      `反向脉冲列 ${stepA.expected.reverseViewColumn} 的 minIndex=${revCol.minIndex}，期望 ${stepA.meta.reverseIndex}`);
    return `peakViewCol=${stepA.expected.peakViewColumn} maxIndex=${stepA.meta.peakIndex}; reverseViewCol=${stepA.expected.reverseViewColumn} minIndex=${stepA.meta.reverseIndex}`;
  });

  check('A2', '32 点/列：批量渲染绘制调用 ≤ 192，且 spy 计数与渲染器自计一致', () => {
    const { spy, result } = runFixed(backend, stepA.model);
    const spyCalls = spy.paintCalls();
    assert(result.drawCalls === spyCalls, `自计 ${result.drawCalls} 与 spy ${spyCalls} 不一致`);
    assert(spyCalls <= MAX_DRAW_CALLS, `绘制调用 ${spyCalls} 超过上限 ${MAX_DRAW_CALLS}`);
    assert(spyCalls < stepA.expected.baselineDrawCalls, '修复后调用数应远小于逐采样实现');
    return `fixedDrawCalls=${spyCalls}/192（fillRect=${spy.counts.fillRect ?? 0}），baseline=3072`;
  });

  check('A3', '32 点/列：96 列最上/最下着色像素行与原数据极值逐列一致', () => {
    const { audit } = runFixed(backend, stepA.model);
    assert(audit.ok, `像素核验失败 ${audit.mismatches.length} 列：${JSON.stringify(audit.mismatches.slice(0, 3))}`);
    const checked = audit.perColumn.filter((c) => !c.empty).length;
    return `mismatches=0；核验非空列=${checked}/${VIEW_WIDTH}`;
  });

  check('A4', '32 点/列：极窄反向脉冲列最下像素为反向色且位于期望行', () => {
    const { ctx, audit } = runFixed(backend, stepA.model);
    const x = stepA.expected.reverseViewColumn;
    const col = audit.perColumn[x];
    const expectedBottom = valueToRow(stepA.meta.reverseAmplitude, stepA.model.domain, VIEW_HEIGHT);
    assert(col.expectedBottom === expectedBottom, '期望行计算异常');
    assert(col.actualBottom === expectedBottom, `实际底行 ${col.actualBottom} != 期望 ${expectedBottom}`);
    const px = readPixelRGBA(ctx, x, expectedBottom);
    assert(rgbEquals(px, COLORS.reverse), `底行像素颜色 ${JSON.stringify(px)} 不是反向色 ${COLORS.reverse}`);
    return `reverseCol=${x} bottomRow=${expectedBottom} pixelRGBA=${JSON.stringify(px)}`;
  });

  check('A5', '32 点/列：最高峰列最上像素为正向色且位于期望行', () => {
    const { ctx, audit } = runFixed(backend, stepA.model);
    const x = stepA.expected.peakViewColumn;
    const col = audit.perColumn[x];
    const expectedTop = valueToRow(stepA.meta.peakAmplitude, stepA.model.domain, VIEW_HEIGHT);
    assert(col.actualTop === expectedTop, `实际顶行 ${col.actualTop} != 期望 ${expectedTop}`);
    const px = readPixelRGBA(ctx, x, expectedTop);
    assert(rgbEquals(px, COLORS.forward), `顶行像素颜色 ${JSON.stringify(px)} 不是正向色 ${COLORS.forward}`);
    return `peakCol=${x} topRow=${expectedTop} pixelRGBA=${JSON.stringify(px)}`;
  });

  check('A6', '回归对照：旧的逐采样实现恰用 3072 次绘制，但峰谷像素位置仍正确', () => {
    const { spy, audit } = runBaseline(backend, stepA.model);
    assert(spy.paintCalls() === 3072, `旧实现调用数应为 3072（96×32），实际 ${spy.paintCalls()}`);
    assert(audit.ok, `旧实现像素核验意外失败：${JSON.stringify(audit.mismatches.slice(0, 3))}`);
    return `baselineDrawCalls=${spy.paintCalls()}（复现题面 3072 次现象）；pixelAudit=ok（峰谷位置正确）`;
  });

  /* ----------------- 题面第二步：45 点/列 + 移动脉冲 + 滚动 ----------------- */

  const stepB = scenarioStepB();

  check('B1', '45 点/列并移动脉冲、滚动 20 列：新峰/谷列位置正确（含列首/列末边界）', () => {
    const canvas = backend.createCanvas(VIEW_WIDTH, VIEW_HEIGHT);
    const columns = renderWaveform(canvas.getContext('2d'), stepB.model).columns;
    assert(columns.length === VIEW_WIDTH, `列数应为 96，实际 ${columns.length}`);
    assert(columns.every((c) => c.count === 45), '每列应含 45 个采样');
    const peakCol = columns[stepB.expected.peakViewColumn];
    const revCol = columns[stepB.expected.reverseViewColumn];
    assert(stepB.expected.peakViewColumn === 5, `期望峰视口列 5，实际 ${stepB.expected.peakViewColumn}`);
    assert(stepB.expected.reverseViewColumn === 40, `期望反向脉冲视口列 40，实际 ${stepB.expected.reverseViewColumn}`);
    assert(peakCol.maxIndex === stepB.meta.peakIndex, '移动后的峰下标不匹配');
    assert(revCol.minIndex === stepB.meta.reverseIndex, '移动后的反向脉冲下标不匹配');
    assert(peakCol.start === stepB.meta.peakIndex, '峰应位于所在列的列首（offset=0）');
    assert(revCol.end - 1 === stepB.meta.reverseIndex, '反向脉冲应位于所在列的列末（offset=44）');
    return `peakViewCol=5 (absIndex=${stepB.meta.peakIndex}, 列首); reverseViewCol=40 (absIndex=${stepB.meta.reverseIndex}, 列末)`;
  });

  check('B2', '45 点/列：修复渲染调用仍 ≤ 192，不随每列点数增长', () => {
    const { spy, result } = runFixed(backend, stepB.model);
    assert(result.drawCalls === spy.paintCalls(), '自计与 spy 不一致');
    assert(spy.paintCalls() <= MAX_DRAW_CALLS, `45 点时调用 ${spy.paintCalls()} 超过 192`);
    assert(spy.paintCalls() < 4320, '应远小于 96×45=4320');
    return `fixedDrawCalls=${spy.paintCalls()}/192（32 点场景为 A2 同量级，点数 +13 不增加列绘制数）`;
  });

  check('B3', '45 点/列：全部 96 列像素极值核验通过', () => {
    const { audit } = runFixed(backend, stepB.model);
    assert(audit.ok, `像素核验失败：${JSON.stringify(audit.mismatches.slice(0, 5))}`);
    return `mismatches=0；96/96 列 top/bottom 与数据一致`;
  });

  check('B4', '45 点/列：移动后仅 1 个采样的极窄反向脉冲仍以反向色出现在期望底行', () => {
    const { ctx, audit } = runFixed(backend, stepB.model);
    const x = stepB.expected.reverseViewColumn;
    const expectedBottom = valueToRow(stepB.meta.reverseAmplitude, stepB.model.domain, VIEW_HEIGHT);
    const col = audit.perColumn[x];
    assert(col.actualBottom === expectedBottom, `底行 ${col.actualBottom} != ${expectedBottom}`);
    const px = readPixelRGBA(ctx, x, expectedBottom);
    assert(rgbEquals(px, COLORS.reverse), `脉冲底像素 ${JSON.stringify(px)} 非反向色`);
    // 脉冲列必须有可见的竖向着色跨度（不是只有一个可能被漏掉的点）
    assert(col.actualTop !== null && col.actualBottom >= col.actualTop, '脉冲列无着色跨度');
    return `pulseSamplesPerColumn=45, pulseWidth=1; col=${x}, bottomRow=${expectedBottom}, RGBA=${JSON.stringify(px)}`;
  });

  check('B5', '滚动后再核对：再滚动 7 列，脉冲移到新列且像素核验仍全部通过', () => {
    const stepB2 = scenarioStepBScrollFurther(stepB, 7);
    const { ctx, audit } = runFixed(backend, stepB2.model);
    assert(audit.ok, `滚动后像素核验失败：${JSON.stringify(audit.mismatches.slice(0, 5))}`);
    const x = stepB2.expected.reverseViewColumn;
    assert(x === 33, `再滚动 7 列后脉冲应在视口列 33，实际 ${x}`);
    const expectedBottom = valueToRow(stepB.meta.reverseAmplitude, stepB2.model.domain, VIEW_HEIGHT);
    const col = audit.perColumn[x];
    assert(col.actualBottom === expectedBottom, `滚动后底行 ${col.actualBottom} != ${expectedBottom}`);
    const px = readPixelRGBA(ctx, x, expectedBottom);
    assert(rgbEquals(px, COLORS.reverse), `滚动后脉冲颜色错误：${JSON.stringify(px)}`);
    return `scroll+7cols -> reverseViewCol=${x}; bottomRow=${expectedBottom}; pixel=反向色; audit=ok`;
  });

  check('B6', '回归对照：旧的逐采样实现 45 点/列恰用 4320 次绘制', () => {
    const { spy, audit } = runBaseline(backend, stepB.model);
    assert(spy.paintCalls() === 4320, `旧实现调用数应为 4320（96×45），实际 ${spy.paintCalls()}`);
    assert(audit.ok, '旧实现像素核验意外失败');
    return `baselineDrawCalls=${spy.paintCalls()}（随点数 32→45 从 3072 涨到 4320）`;
  });

  /* ------------------------------- 边界条件 ------------------------------- */

  check('E1', '映射表：端点/中点手算行号正确且无 NaN', () => {
    assert(valueToRow(1, [-1, 1], 72) === 0, 'v=+1 应映射到第 0 行');
    assert(valueToRow(-1, [-1, 1], 72) === 71, 'v=-1 应映射到第 71 行');
    assert(valueToRow(0, [-1, 1], 72) === 36, 'v=0 在 72 行高下 round(35.5)=36');
    assert(valueToRow(0.5, [-1, 1], 72) === 18, 'v=+0.5 -> 18');
    assert(valueToRow(-0.5, [-1, 1], 72) === 53, 'v=-0.5 -> 53');
    assert(valueToRow(-0.95, [-1, 1], 72) === 69, 'v=-0.95 -> 69');
    assert(valueToRow(0, [0, 0], 72) === 35, '退化量程保护 -> 中间行 35');
    return '7 个映射用例全部符合手算';
  });

  const flat = flatModel(32, 0);
  check('E2', '全平信号：96 列各 1 次绘制（共 96），像素行一致', () => {
    const { spy, audit } = runFixed(backend, flat.model);
    assert(spy.paintCalls() === 96, `全平应 96 次，实际 ${spy.paintCalls()}`);
    assert(audit.ok, `全平像素核验失败：${JSON.stringify(audit.mismatches.slice(0, 3))}`);
    assert(audit.perColumn.every((c) => c.actualTop === 36 && c.actualBottom === 36), '全平应落在第 36 行');
    return 'drawCalls=96；96 列均为第 36 行单个着色像素';
  });

  const narrow = singleNarrowReverseModel(45, 50, 20);
  check('E3', '边界：45 点列中仅 1 个 -0.9 反向采样，极值与颜色仍保留', () => {
    const { ctx, spy, audit } = runFixed(backend, narrow.model);
    assert(spy.paintCalls() === narrow.expected.calls, `应 ${narrow.expected.calls} 次，实际 ${spy.paintCalls()}`);
    assert(audit.ok, `像素核验失败：${JSON.stringify(audit.mismatches.slice(0, 3))}`);
    const x = narrow.expected.column;
    const bottom = valueToRow(narrow.expected.reverseValue, narrow.model.domain);
    assert(audit.perColumn[x].actualBottom === bottom, '单点脉冲底行丢失');
    assert(rgbEquals(readPixelRGBA(ctx, x, bottom), COLORS.reverse), '单点反向脉冲颜色丢失');
    return `col=${x} 内 44 个 +0.2 与 1 个 -0.9；drawCalls=${spy.paintCalls()}；脉冲底行=${bottom} 仍为反向色`;
  });

  const boundaryPulse = boundaryAlignedPulseModel(32, 40);
  check('E4', '边界：脉冲恰在列首样本下标，归属当前列且不污染前一列', () => {
    const canvas = backend.createCanvas(VIEW_WIDTH, VIEW_HEIGHT);
    const columns = renderWaveform(canvas.getContext('2d'), boundaryPulse.model).columns;
    assert(columns[40].minIndex === boundaryPulse.expected.pulseIndex, '列首脉冲应属于第 40 列');
    assert(columns[39].minIndex !== boundaryPulse.expected.pulseIndex, '脉冲不应归入第 39 列');
    assert(columns[39].min > -0.5, `前一列不应出现深谷，min=${columns[39].min}`);
    const { audit } = runFixed(backend, boundaryPulse.model);
    assert(audit.ok, '边界脉冲像素核验失败');
    return `pulseIndex=${boundaryPulse.expected.pulseIndex} = 40*32；col40.minIndex 正确，col39 不受影响`;
  });

  const edge = domainEdgeModel(32);
  check('E5', '边界：列内同时有量程端点 +1/-1，着色覆盖第 0 与第 71 行', () => {
    const { ctx, audit } = runFixed(backend, edge.model);
    assert(audit.ok, `端点像素核验失败：${JSON.stringify(audit.mismatches)}`);
    const c0 = audit.perColumn[0];
    assert(c0.actualTop === 0 && c0.actualBottom === 71, `端点行错误 top=${c0.actualTop} bottom=${c0.actualBottom}`);
    assert(rgbEquals(readPixelRGBA(ctx, 0, 0), COLORS.forward), '顶端应为正向色');
    assert(rgbEquals(readPixelRGBA(ctx, 0, 71), COLORS.reverse), '底端应为反向色');
    return '第 0 列着色跨度 rows 0..71，顶正向/底反向';
  });

  const short = shortDataModel();
  check('E6', '边界：短数据（100 采样 < 96×32）不越界，空列无着色且调用 ≤192', () => {
    const { spy, audit } = runFixed(backend, short.model);
    const nonEmpty = audit.perColumn.filter((c) => !c.empty || c.actualTop !== null).length;
    assert(nonEmpty === short.expected.nonEmptyColumns, `应有 4 个有数据列，实际 ${nonEmpty}`);
    assert(audit.ok, `短数据核验失败：${JSON.stringify(audit.mismatches.slice(0, 5))}`);
    assert(spy.paintCalls() <= MAX_DRAW_CALLS, '短数据调用也不应超过 192');
    return `非空列=4（3×32 + 1×4），空列=92 且无着色；drawCalls=${spy.paintCalls()}`;
  });

  const empty = emptyModel();
  check('E7', '边界：空缓冲返回 0 绘制且不抛异常', () => {
    const { spy, audit } = runFixed(backend, empty.model);
    assert(spy.paintCalls() === 0, `空数据应 0 次绘制，实际 ${spy.paintCalls()}`);
    assert(audit.ok, '空数据核验应通过');
    assert(audit.perColumn.every((c) => c.actualTop === null), '所有列应无着色');
    return 'drawCalls=0；96 列均为空';
  });

  const worst = worstCaseCrossingModel(32);
  check('E8', '性能上限：96 列全部跨零时恰好 192 次绘制（上限可达且不突破）', () => {
    const { spy, result } = runFixed(backend, worst.model);
    assert(spy.paintCalls() === 192, `最坏情况应恰好 192，实际 ${spy.paintCalls()}`);
    assert(result.drawCalls === MAX_DRAW_CALLS, '渲染器自计应为 192');
    const { audit } = runFixed(backend, worst.model);
    assert(audit.ok, '最坏情况像素核验失败');
    return `drawCalls=${spy.paintCalls()} = 96 列 × 2 段；≤ MAX_DRAW_CALLS(192)`;
  });

  const pair = sameExtremaPair();
  check('E9', '关键不变量：列极值不变时，每列 32 点增至 45 点绘制调用数完全不变', () => {
    const r32 = runFixed(backend, pair.a.model);
    const r45 = runFixed(backend, pair.b.model);
    assert(r32.spy.paintCalls() === pair.expectedCalls, `32 点调用 ${r32.spy.paintCalls()} != ${pair.expectedCalls}`);
    assert(r45.spy.paintCalls() === pair.expectedCalls, `45 点调用 ${r45.spy.paintCalls()} != ${pair.expectedCalls}`);
    assert(r32.spy.paintCalls() === r45.spy.paintCalls(), '点数增加不应改变绘制调用数');
    assert(r32.audit.ok && r45.audit.ok, '两组成像像素核验均应通过');
    return `32pts -> ${r32.spy.paintCalls()} calls；45pts -> ${r45.spy.paintCalls()} calls（相同列极值）`;
  });

  const total = results.length;
  const failed = results.filter((r) => !r.ok).length;
  return { results, total, passed: total - failed, failed, ok: failed === 0 };
}
