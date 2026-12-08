// Node 侧真实测试：直接运行与浏览器相同的核心模块
// （合成 RGBA 纹理、颜色 LUT 解码、几何、逐步审计、五类回放脚本）。
// 浏览器端的端到端“真实 Canvas 实际颜色”测试见 tests/browser-tests.html，
// 由 tests/e2e/run-browser-tests.mjs 调用本机 Chrome headless 执行。

import assert from 'assert';
import { mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  TEXTURE_SIZE,
  TEXTURE_COUNT,
  TEXTURE_AREA,
  PEAK_LIMIT_AREA,
  PEAK_LIMIT_TEXTURES,
  PREVIEW_WIDTH,
  PREVIEW_HEIGHT,
  PREVIEW_PIXELS,
  MATCH_THRESHOLD,
  PERF_BUDGET_MS_45,
  FOREIGN_PIXEL_BUDGET_PER_STEP,
  PALETTE_BASE,
} from '../../src/config.js';
import { FAMILIES, SIGNATURES } from '../../src/palette.js';
import { createTextureBuffers, createTextureBuffer } from '../../src/textures.js';
import { decodeImageData, classifyColorExact, buildColorLut } from '../../src/decoder.js';
import {
  mod,
  windowSlots,
  nextPos,
  stepNeighborhood,
  frameVisibleIds,
  textureCanvasX,
} from '../../src/geometry.js';
import { renderStepFrameBuffer, renderRestBuffer } from '../../src/software-render.js';
import { auditStep, runReplay } from '../../src/replay.js';
import { runAllScenarios, SCENARIO_DEFS } from '../../src/scenarios.js';
import {
  SCRIPT_FORWARD_32,
  SCRIPT_MIXED_32,
  SCRIPT_BACKWARD_32,
  SCRIPT_WRAP_SEAM,
  SCRIPT_MIXED_45,
  describeScript,
} from '../../src/scripts.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const resultsDir = path.resolve(__dirname, '../results');
mkdirSync(resultsDir, { recursive: true });

let passed = 0;
let failed = 0;
const records = [];
function test(name, fn) {
  try {
    fn();
    passed += 1;
    records.push({ name, ok: true });
    console.log(`  PASS  ${name}`);
  } catch (err) {
    failed += 1;
    records.push({ name, ok: false, error: String(err && err.stack ? err.stack : err) });
    console.error(`  FAIL  ${name}\n        ${err && err.message ? err.message : err}`);
  }
}
function approx(actual, expected, tol) {
  return Math.abs(actual - expected) <= tol;
}

const buffers = createTextureBuffers();
const frameRenderer = (from, dir, p) => renderStepFrameBuffer(buffers, from, dir, p);
const lut = buildColorLut(SIGNATURES, MATCH_THRESHOLD);

console.log('\n[1] 规格常量（题面数字）');
test('纹理规格为 8 张 128×128，单张面积 16384', () => {
  assert.strictEqual(TEXTURE_COUNT, 8);
  assert.strictEqual(TEXTURE_SIZE, 128);
  assert.strictEqual(TEXTURE_AREA, 128 * 128);
});
test('峰值上限 = 3 张 = 49152 px²；预览后备 = 两张 = 256×128', () => {
  assert.strictEqual(PEAK_LIMIT_TEXTURES, 3);
  assert.strictEqual(PEAK_LIMIT_AREA, 49152);
  assert.strictEqual(PREVIEW_WIDTH, 256);
  assert.strictEqual(PREVIEW_HEIGHT, 128);
  assert.strictEqual(PREVIEW_PIXELS, 32768);
});

console.log('\n[2] 合成 RGBA 纹理（真实像素，非占位）');
test('生成 8 个 128×128 RGBA 缓冲，每个 65536×4 字节', () => {
  assert.strictEqual(buffers.length, 8);
  for (const buf of buffers) {
    assert.strictEqual(buf.width, 128);
    assert.strictEqual(buf.height, 128);
    assert.strictEqual(buf.data.length, 128 * 128 * 4);
  }
});
test('每张纹理都包含其家族基色的真实像素（图案不是空壳）', () => {
  for (let id = 0; id < 8; id += 1) {
    const buf = buffers[id];
    const [r, g, b] = PALETTE_BASE[id];
    let exact = 0;
    for (let p = 0; p < 128 * 128; p += 1) {
      const i = p * 4;
      if (buf.data[i] === r && buf.data[i + 1] === g && buf.data[i + 2] === b) exact += 1;
    }
    assert.ok(exact > 200, `texture ${id} base exact pixels=${exact}`);
  }
});
test('八个基色两两可区分（最小 RGB 距离 > 55）', () => {
  let minD = Infinity;
  let pair = null;
  for (let i = 0; i < 8; i += 1) {
    for (let j = i + 1; j < 8; j += 1) {
      const d = Math.hypot(
        PALETTE_BASE[i][0] - PALETTE_BASE[j][0],
        PALETTE_BASE[i][1] - PALETTE_BASE[j][1],
        PALETTE_BASE[i][2] - PALETTE_BASE[j][2],
      );
      if (d < minD) { minD = d; pair = [i, j]; }
    }
  }
  console.log(`        调色板最小基色间距 = ${minD.toFixed(1)}（纹理 ${pair[0]}/${pair[1]}）`);
  assert.ok(minD > 55);
});
test('classifyColorExact 对八个基色都回解到正确纹理编号', () => {
  PALETTE_BASE.forEach((c, id) => {
    assert.strictEqual(classifyColorExact(c[0], c[1], c[2]), id);
  });
});

console.log('\n[3] 按实际颜色解码的精度');
test('单张纹理缓冲经 LUT 解码后 ≥98% 像素命中自身编号', () => {
  for (let id = 0; id < 8; id += 1) {
    const dec = decodeImageData(buffers[id], lut);
    const ratio = dec.counts[id] / TEXTURE_AREA;
    assert.ok(ratio >= 0.98, `texture ${id} self ratio=${ratio.toFixed(4)} counts=${JSON.stringify(dec.counts)}`);
  }
});
test('单张纹理解码时其它编号的误判总数 ≤ 每图 64 px', () => {
  for (let id = 0; id < 8; id += 1) {
    const dec = decodeImageData(buffers[id], lut);
    const wrong = dec.counts.reduce((s, c, i) => s + (i === id ? 0 : c), 0);
    assert.ok(wrong <= 64, `texture ${id} wrong=${wrong}`);
  }
});

console.log('\n[4] 窗口/共享/环绕几何（正常 + 边界）');
test('每个静止窗口恰好两张不同纹理', () => {
  for (let pos = 0; pos < 8; pos += 1) {
    const [a, b] = windowSlots(pos);
    assert.notStrictEqual(a, b);
    assert.ok(a >= 0 && a < 8 && b >= 0 && b < 8);
  }
});
test('正向相邻窗口恰好共享一张（含 7→0 环绕接缝）', () => {
  for (let pos = 0; pos < 8; pos += 1) {
    const cur = new Set(windowSlots(pos));
    const nxt = new Set(windowSlots(nextPos(pos, 1)));
    const shared = [...cur].filter((x) => nxt.has(x));
    assert.strictEqual(shared.length, 1, `pos=${pos} shared=${shared}`);
    assert.strictEqual(shared[0], mod(pos + 1, 8));
  }
});
test('反向相邻窗口恰好共享一张（含 0→7 环绕接缝）', () => {
  for (let pos = 0; pos < 8; pos += 1) {
    const cur = new Set(windowSlots(pos));
    const prv = new Set(windowSlots(nextPos(pos, -1)));
    const shared = [...cur].filter((x) => prv.has(x));
    assert.strictEqual(shared.length, 1, `pos=${pos} prev shared=${shared}`);
    assert.strictEqual(shared[0], pos);
  }
});
test('任意一步的过渡邻域都是三张互不相同的循环纹理', () => {
  for (const from of [0, 1, 6, 7]) {
    for (const dir of [1, -1]) {
      const ids = stepNeighborhood(from, dir).map((s) => s.textureId);
      assert.strictEqual(new Set(ids).size, 3, `from=${from} dir=${dir} ids=${ids}`);
    }
  }
});
test('采样帧可见集合永远是过渡邻域子集，且整数进度下坐标对齐 16px', () => {
  for (const from of [0, 6, 7]) {
    for (const dir of [1, -1]) {
      for (let k = 0; k < 9; k += 1) {
        const p = k / 8;
        const visible = frameVisibleIds(from, dir, p);
        const involved = new Set(stepNeighborhood(from, dir).map((s) => s.textureId));
        for (const id of visible) assert.ok(involved.has(id));
        for (const slot of stepNeighborhood(from, dir)) {
          const x = textureCanvasX(slot.layoutIndex, from, dir, p);
          assert.strictEqual(x % 16, 0);
        }
      }
    }
  }
});

console.log('\n[5] 静止双窗帧的实际颜色构成');
test('每个静止窗口帧解码出的两张纹理各占约 16384 px，且无第三张证据', () => {
  for (let pos = 0; pos < 8; pos += 1) {
    const frame = renderRestBuffer(buffers, pos);
    const dec = decodeImageData(frame, lut);
    const [a, b] = windowSlots(pos);
    assert.ok(dec.counts[a] >= 16000, `pos=${pos} id${a}=${dec.counts[a]}`);
    assert.ok(dec.counts[b] >= 16000, `pos=${pos} id${b}=${dec.counts[b]}`);
    const third = dec.counts.reduce((s, c, i) => s + (i === a || i === b ? 0 : c), 0);
    assert.ok(third <= 128, `pos=${pos} thirdEvidence=${third} counts=${JSON.stringify(dec.counts)}`);
    assert.ok(dec.other <= 800, `pos=${pos} other=${dec.other}`);
  }
});

console.log('\n[6] 单步审计：逐步口径峰值 = 三张以内');
test('8 个起点 × 2 方向的每一步：步面积接近 49152 且绝不超过上限+容差，外溢颜色在预算内', () => {
  for (let from = 0; from < 8; from += 1) {
    for (const dir of [1, -1]) {
      const step = auditStep(frameRenderer, from, dir, { samples: 9 });
      assert.ok(step.leakCount <= FOREIGN_PIXEL_BUDGET_PER_STEP, `from=${from} dir=${dir} leaks=${step.leakCount} details=${JSON.stringify(step.leakDetails.slice(0, 3))}`);
      assert.ok(step.stepArea <= PEAK_LIMIT_AREA + 256, `stepArea=${step.stepArea}`);
      assert.ok(step.stepTextures >= 2.8, `stepTextures=${step.stepTextures}`);
      assert.ok(step.peakFrameTextures <= 2.0 + 0.02);
    }
  }
});
test('samples=1（只采起点帧）时步口径约为两张，仍满足 ≤3', () => {
  const step = auditStep(frameRenderer, 0, 1, { samples: 1 });
  assert.ok(approx(step.stepTextures, 2, 0.1), `got ${step.stepTextures}`);
  assert.ok(step.stepArea <= PEAK_LIMIT_AREA);
});
test('33 帧细采样（4px 步进）同样满足不变量', () => {
  const step = auditStep(frameRenderer, 7, 1, { samples: 33 });
  assert.ok(step.leakCount <= FOREIGN_PIXEL_BUDGET_PER_STEP * 4, `leaks=${step.leakCount}`);
  assert.ok(step.stepArea <= PEAK_LIMIT_AREA + 256);
  assert.ok(step.stepTextures >= 2.8);
});

console.log('\n[7] 题面五个回放场景（32 / 回退 / 环绕 / 45）');
const all = runAllScenarios(frameRenderer);
test('runAllScenarios 汇总 allPass=true，5 个场景全部通过', () => {
  console.log(`        summary=${JSON.stringify(all.summary)}`);
  assert.strictEqual(all.scenarios.length, 5);
  assert.ok(all.summary.allPass, JSON.stringify(all.scenarios.map((s) => ({ id: s.id, pass: s.pass, peak: s.peakStepTextures, leak: s.leakTotal }))));
  for (const s of all.scenarios) assert.ok(s.pass, `${s.id} 未通过`);
});
test('所有场景的最大步峰值 ≤ 3.01 张，且单帧峰值 ≤ 2.01 张', () => {
  assert.ok(all.summary.maxPeakStepTextures <= PEAK_LIMIT_TEXTURES + 0.01);
  assert.ok(all.summary.maxPeakFrameTextures <= 2.01);
});
test('32 步纯前进的缺陷对照累计值达到 8 张（复现题面现象）', () => {
  const r32 = runReplay(SCRIPT_FORWARD_32, frameRenderer);
  console.log(`        forward-32: 正确步峰值=${r32.peakStepTextures.toFixed(4)} 张；遗留累计=${r32.legacyCumulativeTextures.toFixed(4)} 张；覆盖=${r32.coveredTextures}/8；耗时=${r32.durationMs}ms`);
  assert.ok(r32.pass);
  assert.ok(r32.legacyCumulativeTextures >= 7.5, `legacy=${r32.legacyCumulativeTextures}`);
  assert.strictEqual(r32.coveredTextures, 8);
  assert.ok(r32.defectReachedEight);
});
test('32 步混合、32 步回退、环绕脚本、45 步混合全部满足逐步 ≤3 且零泄漏', () => {
  for (const def of SCENARIO_DEFS) {
    const r = runReplay(def.script, frameRenderer);
    console.log(`        ${def.id}: n=${r.actionCount} peakStep=${r.peakStepTextures.toFixed(4)} frame=${r.peakFrameTextures.toFixed(4)} legacy=${r.legacyCumulativeTextures.toFixed(4)} leak=${r.leakTotal} ${r.durationMs}ms`);
    assert.ok(r.pass, `${def.id} pass=false`);
    assert.ok(r.peakStepArea <= PEAK_LIMIT_AREA + 256, `${def.id} peakArea=${r.peakStepArea}`);
    assert.ok(r.leakTotal <= r.leakBudget, `${def.id} leaks=${r.leakTotal} budget=${r.leakBudget}`);
  }
});
test('45 步混合回放的缺陷对照同样覆盖八张，且耗时低于性能预算', () => {
  const r45 = runReplay(SCRIPT_MIXED_45, frameRenderer);
  assert.ok(r45.coveredTextures === 8, `covered=${r45.coveredTextures} hold=${JSON.stringify(r45.legacyPeakHold)}`);
  assert.ok(r45.legacyCumulativeTextures >= 7.5);
  assert.ok(r45.durationMs <= PERF_BUDGET_MS_45, `duration=${r45.durationMs}ms`);
  assert.ok(all.summary.perfPass);
});

console.log('\n[8] 脚本边界与序列性质');
test('空回放（0 步）安全：峰值 0、通过', () => {
  const r = runReplay([], frameRenderer);
  assert.strictEqual(r.actionCount, 0);
  assert.strictEqual(r.peakStepArea, 0);
  assert.ok(r.pass);
});
test('单步边界：pos=0 下一步与 pos=0 回退、pos=7 下一步的终点正确', () => {
  assert.strictEqual(runReplay([1], frameRenderer, { startPos: 0 }).endPos, 1);
  assert.strictEqual(runReplay([-1], frameRenderer, { startPos: 0 }).endPos, 7);
  assert.strictEqual(runReplay([1], frameRenderer, { startPos: 7 }).endPos, 0);
  const seam = auditStep(frameRenderer, 7, 1);
  assert.deepStrictEqual(seam.involvedIds.sort(), [0, 1, 7]);
  const seamBack = auditStep(frameRenderer, 0, -1);
  assert.deepStrictEqual(seamBack.involvedIds.sort(), [0, 1, 7]);
});
test('环绕脚本长度 16，且确实包含 7→0 与 0→7 接缝跨越并回到 pos=0', () => {
  assert.strictEqual(SCRIPT_WRAP_SEAM.length, 16);
  let pos = 0;
  const crossings = [];
  SCRIPT_WRAP_SEAM.forEach((dir) => {
    const from = pos;
    const to = nextPos(pos, dir);
    if ((from === 7 && to === 0) || (from === 0 && to === 7)) crossings.push([from, to]);
    pos = to;
  });
  assert.strictEqual(pos, 0);
  assert.ok(crossings.some(([a, b]) => a === 7 && b === 0));
  assert.ok(crossings.some(([a, b]) => a === 0 && b === 7));
});
test('脚本元数据：32 前进全 +1；32 回退全 −1；两个混合脚本长度与方向齐全', () => {
  assert.strictEqual(SCRIPT_FORWARD_32.length, 32);
  assert.ok(SCRIPT_FORWARD_32.every((a) => a === 1));
  assert.strictEqual(SCRIPT_BACKWARD_32.length, 32);
  assert.ok(SCRIPT_BACKWARD_32.every((a) => a === -1));
  assert.strictEqual(SCRIPT_MIXED_32.length, 32);
  assert.strictEqual(SCRIPT_MIXED_45.length, 45);
  for (const s of [SCRIPT_MIXED_32, SCRIPT_MIXED_45, SCRIPT_WRAP_SEAM]) {
    const d = describeScript(s);
    assert.ok(d.nextCount > 0 && d.prevCount > 0, JSON.stringify(d));
  }
});
test('完整审计报告可 JSON 序列化且含机器可读结论字段', () => {
  const json = JSON.stringify(all);
  const reparsed = JSON.parse(json);
  assert.strictEqual(reparsed.schema, 'texture-preview-activity-audit/v1');
  assert.strictEqual(reparsed.summary.allPass, true);
  assert.strictEqual(reparsed.control.defectReproduced, true);
  assert.ok(reparsed.scenarios.every((s) => Array.isArray(s.steps) && s.steps.length === s.actionCount));
});

// ---------- 输出机器可读结果 ----------
const nodeReport = {
  suite: 'node-logic-color',
  generatedAt: new Date().toISOString(),
  passed,
  failed,
  total: passed + failed,
  summary: all.summary,
  control: all.control,
  scenarioNumbers: all.scenarios.map((s) => ({
    id: s.id,
    pass: s.pass,
    peakStepTextures: s.peakStepTextures,
    peakFrameTextures: s.peakFrameTextures,
    legacyCumulativeTextures: s.legacyCumulativeTextures,
    leakTotal: s.leakTotal,
    durationMs: s.durationMs,
  })),
  records,
};
writeFileSync(path.join(resultsDir, 'node-report.json'), JSON.stringify(nodeReport, null, 2));

console.log(`\nNode 测试结果：${passed} 通过 / ${failed} 失败（共 ${passed + failed}）`);
console.log(`报告已写入 tests/results/node-report.json`);
if (failed > 0) {
  console.error('NODE_TESTS_FAILED');
  process.exit(1);
}
console.log('NODE_TESTS_PASS');
