/**
 * tests/browser-tests.js — real browser test suite for the stamp-alpha crop.
 *
 * Runs in tests/browser-tests.html against the SAME modules the app uses and
 * additionally drives the real index.html inside an iframe (pointer drag,
 * restore, reset, app readback stats). Every pixel claim comes from an actual
 * getImageData read by the independent downstream sampler.
 *
 * Outputs: window.__TEST_REPORT__ and <script id="test-report" type="application/json">
 * which tools/run-browser-tests.mjs extracts from headless Chrome's DOM dump.
 */

import {
  createScene,
  createSampleScene,
  dragPositions,
} from '../src/model.js';
import { StampCropCompositor } from '../src/compositor.js';
import { ReadbackMeter } from '../src/readback-meter.js';
import { sampleCanvas, verifyCrop, verifyOriginal, samplesEqual } from '../src/downstream-sampler.js';

const results = [];
const perfRows = [];

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitForAppFrame(timeoutMs = 15000) {
  const iframe = document.getElementById('app-frame');
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    const win = iframe.contentWindow;
    if (win && win.__stampApp && win.__stampApp.canvas) {
      // Give the module boot + first syncControls a tick.
      await sleep(60);
      return win;
    }
    await sleep(80);
  }
  throw new Error('iframe app window.__stampApp did not become ready');
}

async function test(name, fn) {
  const t0 = performance.now();
  try {
    const detail = await fn();
    results.push({ name, ok: true, ms: Math.round((performance.now() - t0) * 100) / 100, detail: detail ?? '' });
    console.log(`PASS ${name}${detail ? ` — ${detail}` : ''}`);
  } catch (err) {
    results.push({
      name,
      ok: false,
      ms: Math.round((performance.now() - t0) * 100) / 100,
      detail: `${err?.message ?? String(err)}${err?.stack ? `\n${String(err.stack).split('\n').slice(0, 4).join('\n')}` : ''}`,
    });
    console.error(`FAIL ${name}:`, err);
  }
  renderResults();
  renderBanner();
}

// Tiny assertion kit usable both as assert(cond, msg) and assert.equal /
// assert.deepEqual / assert.ok (the suite uses all three styles).
function assert(cond, message) {
  if (!cond) throw new Error(message ?? 'assertion failed');
}
assert.ok = (cond, message) => assert(cond, message ?? 'assert.ok failed');
assert.equal = (actual, expected, message) => {
  if (!Object.is(actual, expected)) {
    throw new Error(`${message ?? 'assert.equal'}: expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`);
  }
};
assert.notEqual = (actual, expected, message) => {
  if (Object.is(actual, expected)) throw new Error(`${message ?? 'assert.notEqual'}: values are both ${JSON.stringify(actual)}`);
};
assert.deepEqual = (actual, expected, message) => {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) throw new Error(`${message ?? 'assert.deepEqual'}: expected ${e}, got ${a}`);
};

function makeCanvas(width, height) {
  const c = document.createElement('canvas');
  c.width = width;
  c.height = height;
  return c;
}

/** Full downstream verify of a compositor's current output. */
function checkCompositor(comp, scene, meter, opts = {}) {
  const sample = sampleCanvas(comp.canvas, { meter, phase: 'downstream' });
  const report = verifyCrop(sample, scene, { alphaTolerance: opts.alphaTolerance ?? 1 });
  return { report, sample };
}

function probePixel(sample, x, y) {
  const i = (y * sample.width + x) * 4;
  return [sample.data[i], sample.data[i + 1], sample.data[i + 2], sample.data[i + 3]];
}

function clientCoords(win, canvas, bx, by) {
  const rect = canvas.getBoundingClientRect();
  return {
    clientX: rect.left + ((bx + 0.5) / canvas.width) * rect.width,
    clientY: rect.top + ((by + 0.5) / canvas.height) * rect.height,
  };
}

function dispatchPointer(win, canvas, type, pointerId, coords) {
  const event = new win.PointerEvent(type, {
    bubbles: true,
    cancelable: true,
    composed: true,
    pointerId,
    pointerType: 'mouse',
    isPrimary: true,
    button: type === 'pointerup' ? 0 : 0,
    buttons: type === 'pointerup' ? 0 : 1,
    clientX: coords.clientX,
    clientY: coords.clientY,
  });
  canvas.dispatchEvent(event);
}

async function run() {
  const meter = new ReadbackMeter().install();
  const win = await waitForAppFrame();

  // -----------------------------------------------------------------------
  // Group 1: the public sample, exactly as described in the task statement.
  // -----------------------------------------------------------------------
  await test('公开样例 37×17：两端 RGBA 全零', () => {
    const scene = createSampleScene();
    const comp = new StampCropCompositor(makeCanvas(37, 17), scene, { meter });
    const { report, sample } = checkCompositor(comp, scene, meter);
    assert(report.ok, `逐像素核对失败 ${report.mismatchCount} 处：${JSON.stringify(report.mismatches.slice(0, 3))}`);
    const ends = [];
    for (const x of [0, 1, 35, 36]) {
      for (let y = 0; y < 17; y += 1) {
        const px = probePixel(sample, x, y);
        assert(px[0] === 0 && px[1] === 0 && px[2] === 0 && px[3] === 0,
          `端像素 (${x},${y}) 应为全零，实际 [${px.join(',')}]`);
      }
      ends.push(`x=${x}列17行全零`);
    }
    return `${ends.join('；')}；下游读回 ${sample.byteLength} B`;
  });

  await test('公开样例 37×17：内部保留原红/原蓝且 alpha 与 128 相差≤1', () => {
    const scene = createSampleScene();
    const comp = new StampCropCompositor(makeCanvas(37, 17), scene, { meter });
    const { report, sample } = checkCompositor(comp, scene, meter);
    assert(report.ok, `逐像素核对失败 ${report.mismatchCount} 处：${JSON.stringify(report.mismatches.slice(0, 5))}`);
    const redProbe = probePixel(sample, 10, 8);
    const redBoundary = probePixel(sample, 17, 16);
    const blueBoundary = probePixel(sample, 18, 0);
    const blueProbe = probePixel(sample, 30, 12);
    assert(JSON.stringify(redProbe.slice(0, 3)) === '[255,0,0]', `红区 RGB 被改变：[${redProbe.join(',')}]`);
    assert(JSON.stringify(redBoundary.slice(0, 3)) === '[255,0,0]', `分界左红异常：[${redBoundary.join(',')}]`);
    assert(JSON.stringify(blueBoundary.slice(0, 3)) === '[0,0,255]', `分界右蓝异常：[${blueBoundary.join(',')}]`);
    assert(JSON.stringify(blueProbe.slice(0, 3)) === '[0,0,255]', `蓝区 RGB 被改变：[${blueProbe.join(',')}]`);
    for (const px of [redProbe, redBoundary, blueBoundary, blueProbe]) {
      assert(Math.abs(px[3] - 128) <= 1, `alpha ${px[3]} 偏离 128 超过 1`);
    }
    // The black stamp must not darken the colour: red channel stays 255.
    assert(redProbe[0] === 255 && blueProbe[2] === 255, '原色被黑色蒙版混色');
    return `实测探针 红(10,8)=[${redProbe.join(',')}] 红(17,16)=[${redBoundary.join(',')}] 蓝(18,0)=[${blueBoundary.join(',')}] 蓝(30,12)=[${blueProbe.join(',')}]；覆盖区 alpha 分布 ${JSON.stringify(report.alphaHistogram)}`;
  });

  // -----------------------------------------------------------------------
  // Group 2: 37×17 and larger frames, SAME synthesis code path/round rules.
  // -----------------------------------------------------------------------
  const sizeFamily = [
    [37, 17], [38, 17], [37, 18], [64, 32], [128, 64],
    [256, 128], [512, 224], [1024, 448], [1920, 882],
  ];
  for (const [w, h] of sizeFamily) {
    await test(`画幅族 ${w}×${h}：同一轮合成逐像素符合规格`, () => {
      const scene = createScene(w, h, { endInset: 2 });
      const comp = new StampCropCompositor(makeCanvas(w, h), scene, { meter });
      const t0 = performance.now();
      const { report, sample } = checkCompositor(comp, scene, meter);
      const ms = performance.now() - t0;
      assert(report.ok, `${w}×${h} 偏差 ${report.mismatchCount}：${JSON.stringify(report.mismatches.slice(0, 3))}`);
      perfRows.push({ kind: 'verify', width: w, height: h, pixels: w * h, verifyMs: Math.round(ms * 100) / 100, sampledBytes: sample.byteLength, alphaMin: report.alphaMin, alphaMax: report.alphaMax });
      return `checked=${report.checked} mismatches=0 covered=${report.coveredCount} zero=${report.zeroCount} alpha=[${report.alphaMin},${report.alphaMax}] sample=${sample.byteLength}B`;
    });
  }

  // -----------------------------------------------------------------------
  // Group 3: boundary conditions.
  // -----------------------------------------------------------------------
  await test('边界：印章 alpha=0 时整幅 RGBA 全零（即使底纹不透明）', () => {
    const scene = createScene(64, 32, { alphaByte: 0 });
    const comp = new StampCropCompositor(makeCanvas(64, 32), scene, { meter });
    const { report, sample } = checkCompositor(comp, scene, meter);
    assert(report.ok, `alpha=0 场景偏差 ${report.mismatchCount}`);
    const px = probePixel(sample, 32, 16);
    assert.deepEqual(Array.from(px), [0, 0, 0, 0]);
    return `64×32 全部 ${report.zeroCount} 像素为 (0,0,0,0)`;
  });

  await test('边界：alpha=255 且印章全覆盖时输出等于原图', () => {
    const scene = createScene(48, 24, {
      stampX: 0, stampY: 0, stampW: 48, stampH: 24, alphaByte: 255,
    });
    const comp = new StampCropCompositor(makeCanvas(48, 24), scene, { meter });
    const { report } = checkCompositor(comp, scene, meter, { alphaTolerance: 0 });
    assert(report.ok, `不透明全覆盖偏差 ${report.mismatchCount}：${JSON.stringify(report.mismatches.slice(0, 5))}`);
    return `48×24 与原色完全一致，mismatch=0，alpha 全部 255`;
  });

  await test('边界：印章完全移出画幅（右侧）时输出全零', () => {
    const scene = createScene(37, 17, { stampX: 37 + 5, stampY: 0, stampW: 10, stampH: 17 });
    const comp = new StampCropCompositor(makeCanvas(37, 17), scene, { meter });
    const { report } = checkCompositor(comp, scene, meter);
    assert(report.ok, `离框印章偏差 ${report.mismatchCount}`);
    assert.equal(report.coveredCount, 0);
    return `covered=0 zero=${report.zeroCount}`;
  });

  await test('边界：印章部分超出左缘时只裁切交集', () => {
    const scene = createScene(37, 17, { stampX: -6, stampY: 0, stampW: 10, stampH: 17, alphaByte: 128 });
    const comp = new StampCropCompositor(makeCanvas(37, 17), scene, { meter });
    const { report, sample } = checkCompositor(comp, scene, meter);
    assert(report.ok, `左缘越界偏差 ${report.mismatchCount}：${JSON.stringify(report.mismatches.slice(0, 5))}`);
    // Intersection is x = 0..3 (four columns); x=4 onward must be zero.
    for (let y = 0; y < 17; y += 1) {
      const a0 = probePixel(sample, 0, y)[3];
      assert.ok(Math.abs(a0 - 128) <= 1, `交集列 alpha=${a0} at y=${y}`);
      assert.deepEqual(Array.from(probePixel(sample, 4, y)), [0, 0, 0, 0], `x=4,y=${y} 应全零`);
    }
    return `交集 x=0..3 保留裁切，x>=4 全零`;
  });

  await test('边界：印章部分超出上缘（Y 方向交集）', () => {
    const scene = createScene(37, 17, { stampX: 2, stampY: -4, stampW: 33, stampH: 8, alphaByte: 128 });
    const comp = new StampCropCompositor(makeCanvas(37, 17), scene, { meter });
    const { report, sample } = checkCompositor(comp, scene, meter);
    assert(report.ok, `上缘越界偏差 ${report.mismatchCount}：${JSON.stringify(report.mismatches.slice(0, 5))}`);
    assert.ok(Math.abs(probePixel(sample, 10, 0)[3] - 128) <= 1, 'y=0 在交集内');
    assert.deepEqual(Array.from(probePixel(sample, 10, 4)), [0, 0, 0, 0], 'y=4 在印章外');
    return 'Y 交集 y=0..3 正确，y>=4 全零';
  });

  await test('边界：alpha 字节扫掠 1..255，RGB 恒为原色且 alpha 偏差≤1', () => {
    const observed = {};
    const values = [1, 2, 3, 64, 127, 128, 129, 200, 254, 255];
    for (const a of values) {
      const scene = createScene(64, 32, { stampX: 0, stampY: 0, stampW: 64, stampH: 32, alphaByte: a });
      const comp = new StampCropCompositor(makeCanvas(64, 32), scene, { meter });
      const { report, sample } = checkCompositor(comp, scene, meter, { alphaTolerance: 1 });
      assert(report.ok, `alpha=${a} 偏差 ${report.mismatchCount}：${JSON.stringify(report.mismatches.slice(0, 3))}`);
      const red = probePixel(sample, 10, 10);
      const blue = probePixel(sample, 50, 20);
      assert.deepEqual(red.slice(0, 3), [255, 0, 0], `alpha=${a} 红 RGB 改变`);
      assert.deepEqual(blue.slice(0, 3), [0, 0, 255], `alpha=${a} 蓝 RGB 改变`);
      observed[a] = { redAlpha: red[3], blueAlpha: blue[3], range: [report.alphaMin, report.alphaMax] };
    }
    return `实测 alpha 映射 ${JSON.stringify(observed)}`;
  });

  await test('边界：极小画幅 1×1 / 2×17 / 37×1 不崩溃且语义自洽', () => {
    for (const [w, h, splitX] of [[1, 1, 1], [2, 17, 1], [37, 1, 18]]) {
      const scene = createScene(w, h, { splitX, endInset: 0, stampX: 0, stampY: 0, stampW: w, stampH: h, alphaByte: 128 });
      const comp = new StampCropCompositor(makeCanvas(w, h), scene, { meter });
      const { report } = checkCompositor(comp, scene, meter);
      assert(report.ok, `${w}×${h} 偏差 ${report.mismatchCount}`);
    }
    return '1×1、2×17、37×1 全部通过规格核对';
  });

  // -----------------------------------------------------------------------
  // Group 4: dragging changes position; frames are deterministic.
  // -----------------------------------------------------------------------
  await test('拖动位置序列：每一处都逐像素符合模型，重复渲染字节一致', () => {
    const scene = createScene(128, 64, { endInset: 2 });
    const comp = new StampCropCompositor(makeCanvas(128, 64), scene, { meter });
    const positions = dragPositions();
    let worst = 0;
    for (const p of positions) {
      comp.setStamp({ x: p.x, y: p.y });
      const current = comp.getScene();
      assert.equal(current.stamp.x, p.x, '位置 X 未生效');
      assert.equal(current.stamp.y, p.y, '位置 Y 未生效');
      const { report } = checkCompositor(comp, current, meter);
      worst = Math.max(worst, report.mismatchCount);
      assert(report.ok, `位置 (${p.x},${p.y}) 偏差 ${report.mismatchCount}：${JSON.stringify(report.mismatches.slice(0, 3))}`);
      comp.render();
      const a = sampleCanvas(comp.canvas, { meter, phase: 'downstream' });
      comp.render();
      const b = sampleCanvas(comp.canvas, { meter, phase: 'downstream' });
      assert(samplesEqual(a, b), `位置 (${p.x},${p.y}) 重复渲染不确定`);
    }
    return `遍历 ${positions.length} 个位置（含负值与远移出框），最大 mismatch=${worst}，重复帧字节一致`;
  });

  await test('移动确实改变输出：同一探针在不同印章位置下结果不同', () => {
    const scene = createScene(128, 64, { endInset: 0, stampX: 0, stampY: 0, stampW: 40, stampH: 64, alphaByte: 128 });
    const comp = new StampCropCompositor(makeCanvas(128, 64), scene, { meter });
    const s1 = sampleCanvas(comp.canvas, { meter, phase: 'downstream' });
    const before = probePixel(s1, 20, 32); // inside stamp at x=0..39
    comp.setStamp({ x: 80, y: 0 });
    const s2 = sampleCanvas(comp.canvas, { meter, phase: 'downstream' });
    const after = probePixel(s2, 20, 32); // now outside stamp -> zero
    assert(Math.abs(before[3] - 128) <= 1, `移动前探针应半透明，实际 [${before.join(',')}]`);
    assert.deepEqual(Array.from(after), [0, 0, 0, 0], `移动后探针应全零，实际 [${after.join(',')}]`);
    return `探针 (20,32) 移动前 [${before.join(',')}] → 移动后 [${after.join(',')}]`;
  });

  // -----------------------------------------------------------------------
  // Group 5: original is recoverable after destructive-looking operations.
  // -----------------------------------------------------------------------
  await test('还原原图：renderOriginal 输出与不可变底纹画布逐字节相同', () => {
    const scene = createSampleScene();
    const comp = new StampCropCompositor(makeCanvas(37, 17), scene, { meter });
    comp.setStamp({ x: -3, y: 2, alphaByte: 200 });
    comp.renderOriginal();
    const out = sampleCanvas(comp.canvas, { meter, phase: 'downstream' });
    const base = sampleCanvas(comp.backgroundCanvas, { meter, phase: 'downstream' });
    assert(samplesEqual(out, base), '还原输出与底纹源画布不一致');
    const verified = verifyOriginal(out, scene);
    assert(verified.ok, `原图核对偏差 ${verified.mismatchCount}`);
    // And cropping can be brought back.
    comp.setStamp(createSampleScene().stamp);
    const back = checkCompositor(comp, createSampleScene(), meter);
    assert(back.report.ok, `复位裁切失败 ${back.report.mismatchCount}`);
    return '拖动/改 alpha 后 renderOriginal 与底纹源字节相同；重新裁切仍通过样例';
  });

  // -----------------------------------------------------------------------
  // Group 6: zero readback byte budget for the synthesis rounds.
  // -----------------------------------------------------------------------
  await test('读回预算：37×17 及更大画幅的多轮拖动合成，合成阶段读回 0 次 0 字节', () => {
    const before = meter.statsFor('synthesis');
    const roundSizes = [[37, 17], [74, 34], [148, 68], [296, 136]];
    const positions = dragPositions();
    let rounds = 0;
    for (const [w, h] of roundSizes) {
      const scene = createScene(w, h, { endInset: 2 });
      const comp = new StampCropCompositor(makeCanvas(w, h), scene, { meter });
      for (let i = 0; i < 40; i += 1) {
        const p = positions[i % positions.length];
        comp.setStamp({ x: p.x + (i % 3) * 7, y: p.y + (i % 5) * 2 });
        rounds += 1;
      }
      // Final canonical frame must still be verifiable downstream.
      comp.setScene(createScene(w, h, { endInset: 2 }));
      const { report } = checkCompositor(comp, comp.getScene(), meter);
      assert(report.ok, `预算轮次末尾 ${w}×${h} 核对失败 ${report.mismatchCount}`);
    }
    const after = meter.statsFor('synthesis');
    const dCalls = after.calls - before.calls;
    const dBytes = after.bytes - before.bytes;
    assert.equal(dCalls, 0, `合成阶段发生 ${dCalls} 次读回`);
    assert.equal(dBytes, 0, `合成阶段读回 ${dBytes} 字节，预算为 0`);
    const down = meter.statsFor('downstream');
    assert.ok(down.bytes > 0, '下游采样应已读取真实字节');
    return `${rounds} 轮合成（含建引擎/拖动/重设画幅）合成读回 calls=${dCalls} bytes=${dBytes}；累计下游采样 calls=${down.calls} bytes=${down.bytes}`;
  });

  await test('静态源码审计（浏览器内复跑）：compositor.js 无读回调用', async () => {
    const src = await fetch('../src/compositor.js', { cache: 'no-store' }).then((r) => r.text());
    const forbidden = [/\.getImageData\s*\(/, /\.readPixels\s*\(/, /\.toDataURL\s*\(/, /\.toBlob\s*\(/];
    const hit = forbidden.filter((re) => re.test(src));
    assert(hit.length === 0, `compositor.js 发现禁止的读回模式：${hit.map((r) => r.source).join(', ')}`);
    assert(src.includes("destination-in"), '合成应使用 destination-in 蒙版裁切');
    return 'compositor.js 仅含绘制调用，读回只存在于 downstream-sampler.js';
  });

  // -----------------------------------------------------------------------
  // Group 7: performance verification at 37x17 and larger frames.
  // The synthesis cost measured here is the synchronous script dispatch of the
  // two canvas draws (rasterisation is deferred to the browser pipeline and,
  // critically, never reads pixels back to JS). A separate downstream
  // getImageData timing shows the independent sampling cost.
  // -----------------------------------------------------------------------
  const perfSizes = [
    { w: 37, h: 17, rounds: 120, ceilingAvgMs: 2 },
    { w: 128, h: 64, rounds: 80, ceilingAvgMs: 5 },
    { w: 1920, h: 882, rounds: 40, ceilingAvgMs: 60 },
    { w: 3840, h: 1764, rounds: 20, ceilingAvgMs: 150 },
  ];
  for (const cfg of perfSizes) {
    const { w, h, rounds, ceilingAvgMs } = cfg;
    await test(`性能 ${w}×${h}：${rounds} 轮拖动重绘 + 下游全帧采样计时`, () => {
      const scene = createScene(w, h, { endInset: 2 });
      const comp = new StampCropCompositor(makeCanvas(w, h), scene, { meter });
      const positions = dragPositions();
      for (let i = 0; i < 12; i += 1) {
        comp.setStamp({ x: positions[i % positions.length].x + i, y: positions[i % positions.length].y });
      }
      const durs = [];
      const batchT0 = performance.now();
      for (let i = 0; i < rounds; i += 1) {
        const p = positions[i % positions.length];
        const t0 = performance.now();
        comp.setStamp({ x: p.x + (i % 4) * 11, y: p.y + (i % 3) * 5 });
        durs.push(performance.now() - t0);
      }
      const batchMs = performance.now() - batchT0;
      durs.sort((a, b) => a - b);
      const median = durs[durs.length >> 1];
      const p95 = durs[Math.min(durs.length - 1, Math.ceil(durs.length * 0.95) - 1)];
      const max = durs[durs.length - 1];
      const avg = batchMs / rounds;

      const sampleT0 = performance.now();
      const sample = sampleCanvas(comp.canvas, { meter, phase: 'downstream' });
      const sampleMs = performance.now() - sampleT0;
      assert.equal(sample.byteLength, w * h * 4, 'downstream sample byte count must be w*h*4');
      assert(avg <= ceilingAvgMs, `平均合成派发 ${avg.toFixed(2)}ms 超过宽松上限 ${ceilingAvgMs}ms`);

      perfRows.push({
        kind: 'render', width: w, height: h, rounds,
        batchMs: round2(batchMs), avgRenderMs: round3(avg),
        medianMs: round3(median), p95Ms: round2(p95), maxMs: round2(max),
        downstreamSampleMs: round2(sampleMs), sampledBytes: sample.byteLength,
      });
      return `合成平均 ${avg.toFixed(3)}ms/轮（${rounds} 轮批 ${batchMs.toFixed(1)}ms；中位 ${median.toFixed(3)} p95 ${p95.toFixed(2)} max ${max.toFixed(2)}）；下游全帧读回 ${sampleMs.toFixed(1)}ms / ${sample.byteLength} B`;
    });
  }

  // -----------------------------------------------------------------------
  // Group 8: the REAL index.html app inside the iframe + real pointer events.
  // -----------------------------------------------------------------------
  const app = win.__stampApp;
  const appCanvas = app.canvas;

  await test('真实应用启动：默认即为 37×17 公开样例场景', () => {
    const s = app.getScene();
    assert.equal(s.width, 37);
    assert.equal(s.height, 17);
    assert.deepEqual(s.stamp, { x: 2, y: 0, w: 33, h: 17, alphaByte: 128 });
    assert.equal(app.getViewMode(), 'crop');
    const report = app.verifyNow();
    assert(report.ok, `应用首帧核对失败 ${report.mismatchCount}：${JSON.stringify(report.mismatches.slice(0, 3))}`);
    return `app.verifyNow ok=true checked=${report.checked} alpha=[${report.alphaMin},${report.alphaMax}]`;
  });

  await test('真实应用：合成路径读回统计为 0 调用 0 字节', () => {
    const stats = app.getReadbackStats();
    assert.equal(stats.synthesis.calls, 0, `app synthesis calls=${stats.synthesis.calls}`);
    assert.equal(stats.synthesis.bytes, 0, `app synthesis bytes=${stats.synthesis.bytes}`);
    assert.ok(stats.downstream.bytes > 0, '应用的核对按钮路径应产生下游读回');
    return `app 合成 ${stats.synthesis.calls} calls / ${stats.synthesis.bytes} B；下游 ${stats.downstream.calls} calls / ${stats.downstream.bytes} B`;
  });

  await test('真实应用：派发指针事件拖动印章到 (10,1) 并重合成核对', () => {
    const s0 = app.getScene();
    const pointerId = 7;
    // Grab at backing (s0.x+10, s0.y+8) -> grab offset (10,8).
    const grab = clientCoords(win, appCanvas, s0.stamp.x + 10, s0.stamp.y + 8);
    dispatchPointer(win, appCanvas, 'pointerdown', pointerId, grab);
    // Move pointer to backing (20,9) -> stamp origin = (20-10, 9-8) = (10,1).
    const mid = clientCoords(win, appCanvas, 15, 8);
    dispatchPointer(win, appCanvas, 'pointermove', pointerId, mid);
    const target = clientCoords(win, appCanvas, 20, 9);
    dispatchPointer(win, appCanvas, 'pointermove', pointerId, target);
    dispatchPointer(win, appCanvas, 'pointerup', pointerId, target);
    const s1 = app.getScene();
    assert.equal(s1.stamp.x, 10, `拖动后 X=${s1.stamp.x}，期望 10`);
    assert.equal(s1.stamp.y, 1, `拖动后 Y=${s1.stamp.y}，期望 1`);
    const report = app.verifyNow();
    assert(report.ok, `拖动后应用输出核对失败 ${report.mismatchCount}：${JSON.stringify(report.mismatches.slice(0, 3))}`);
    return `拖动后印章 ${JSON.stringify(s1.stamp)}；app 逐像素核对通过`;
  });

  await test('真实应用：方向键微调印章位置', () => {
    const before = app.getScene().stamp.x;
    appCanvas.dispatchEvent(new win.KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true, cancelable: true }));
    const after = app.getScene().stamp.x;
    assert.equal(after, before + 1, `右方向键应 +1：${before} -> ${after}`);
    return `X ${before} -> ${after}`;
  });

  await test('真实应用：还原原图 -> 下游核对原图 -> 复位样例恢复裁切', () => {
    const restored = app.restoreOriginal();
    assert.equal(restored.mode, 'original');
    const originalReport = app.verifyNow();
    assert.equal(originalReport.kind, 'original');
    assert(originalReport.ok, `原图还原核对失败 ${originalReport.mismatchCount}`);
    const reset = app.resetFixture();
    assert.equal(reset.width, 37);
    assert.deepEqual(reset.stamp, { x: 2, y: 0, w: 33, h: 17, alphaByte: 128 });
    const cropReport = app.verifyNow();
    assert(cropReport.ok, `复位后裁切核对失败 ${cropReport.mismatchCount}`);
    return 'restoreOriginal 逐像素等于左红右蓝原图；resetFixture 回到公开样例并通过核对';
  });

  await test('真实应用：切换 74×34 画幅后同一引擎路径正确', () => {
    const s = app.setSize(74, 34);
    assert.equal(s.width, 74);
    assert.equal(s.height, 34);
    const report = app.verifyNow();
    assert(report.ok, `74×34 应用核对失败 ${report.mismatchCount}：${JSON.stringify(report.mismatches.slice(0, 3))}`);
    app.resetFixture();
    return 'app.setSize(74,34) 输出逐像素通过，随后复位 37×17';
  });

  // -----------------------------------------------------------------------
  // Finalize report.
  // -----------------------------------------------------------------------
  const synth = meter.statsFor('synthesis');
  const down = meter.statsFor('downstream');
  const report = {
    schema: 'stamp-alpha-crop-browser-report/1',
    generatedAt: new Date().toISOString(),
    userAgent: navigator.userAgent,
    viewport: { width: window.innerWidth, height: window.innerHeight },
    summary: {
      total: results.length,
      passed: results.filter((r) => r.ok).length,
      failed: results.filter((r) => !r.ok).length,
    },
    readbackBudget: {
      synthesisCalls: synth.calls,
      synthesisBytes: synth.bytes,
      downstreamCalls: down.calls,
      downstreamBytes: down.bytes,
      budgetBytes: 0,
    },
    performance: perfRows,
    tests: results,
  };
  publishReport(report);
}

function round2(n) {
  return Math.round(n * 100) / 100;
}

function round3(n) {
  return Math.round(n * 1000) / 1000;
}

function renderBanner(report) {
  const el = document.getElementById('summary');
  if (report?.summary) {
    const rb = report.readbackBudget;
    el.textContent = `结果：${report.summary.passed}/${report.summary.total} 通过，${report.summary.failed} 失败`
      + (rb ? ` · 合成读回 ${rb.synthesisBytes} B（预算 ${rb.budgetBytes}）· 下游采样 ${rb.downstreamBytes} B` : '');
    el.className = report.summary.failed === 0 ? 'pass' : 'fail';
  } else {
    const passed = results.filter((r) => r.ok).length;
    el.textContent = results.length
      ? `测试运行中… 已完成 ${results.length} 项（${passed} 通过 / ${results.length - passed} 失败）`
      : '测试运行中…';
    el.className = '';
  }
}

function renderFinal(report) {
  try {
    renderBanner(report);
    renderResults();
  } catch (renderErr) {
    // The JSON report is the machine-readable deliverable; a DOM render issue
    // must never prevent it from being published.
    console.error('render error:', renderErr);
  }
}

function renderResults() {
  const root = document.getElementById('results');
  if (!results.length) {
    root.innerHTML = '';
    return;
  }
  const rows = results.map((r) => `<tr class="${r.ok ? 'pass' : 'fail'}">
    <td>${r.ok ? '✓' : '✗'} ${escapeHtml(r.name)}<br><span class="muted">${r.ms} ms</span></td>
    <td class="detail">${escapeHtml(typeof r.detail === 'string' ? r.detail : JSON.stringify(r.detail))}</td>
  </tr>`).join('');
  root.innerHTML = `<table><thead><tr><th style="width:46%">用例</th><th>实测细节 / 错误</th></tr></thead><tbody>${rows}</tbody></table>`;
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function publishReport(report) {
  window.__TEST_REPORT__ = report;
  const tag = document.getElementById('test-report');
  tag.textContent = JSON.stringify(report);
  renderFinal(report);
}

run().then(
  () => { /* report is published inside run() */ },
  (err) => {
    const report = {
      schema: 'stamp-alpha-crop-browser-report/1',
      generatedAt: new Date().toISOString(),
      summary: {
        total: results.length + 1,
        passed: results.filter((r) => r.ok).length,
        failed: results.filter((r) => !r.ok).length + 1,
      },
      readbackBudget: null,
      performance: perfRows,
      tests: [...results, { name: 'suite-bootstrap', ok: false, ms: 0, detail: `${err?.message ?? String(err)}\n${err?.stack ?? ''}` }],
    };
    publishReport(report);
  },
);
