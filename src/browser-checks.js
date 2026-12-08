/**
 * 浏览器专属核验：在真实 Canvas 2D 上绘制合成场景，
 * 用“经过计数包装器的取样器读取”跑场景 A/B，
 * 再用完全独立的 1×1 getImageData 逐点读取作为画面 oracle（不计入取样器成本），
 * 并把软件栅格缓冲与浏览器整帧 getImageData 做一致性比对。
 *
 * 该模块只在浏览器页面中被 app.js 调用；Node 套件使用 tests/suite.js。
 */
import { sampleColors, createCountingReader, checkBudget } from './sampler.js';
import {
  LAYERS,
  SIZE,
  rasterizeScene,
  drawSceneToContext,
} from './scene.js';
import { SCENARIO_A, SCENARIO_B } from './fixtures.js';

export function runBrowserLiveChecks(sceneCanvas) {
  const ctx = sceneCanvas.getContext('2d', { willReadFrequently: true });
  drawSceneToContext(ctx, LAYERS);

  const checks = [];
  const record = (name, ok, detail) => checks.push({ name, ok: !!ok, detail });

  for (const sc of [SCENARIO_A, SCENARIO_B]) {
    // 计数包装器只包裹取样器使用的读取路径。
    const counter = createCountingReader(ctx);
    const started =
      typeof performance !== 'undefined' && performance.now ? performance.now() : Date.now();
    const out = sampleColors(sc.coords, counter);
    const ended =
      typeof performance !== 'undefined' && performance.now ? performance.now() : Date.now();
    const ms = Math.max(0, ended - started);

    // 独立 oracle：直接对同一画布逐点 1×1 读取（不经过 counter）。
    let mismatches = 0;
    let firstBad = null;
    for (let i = 0; i < sc.coords.length; i += 1) {
      const c = sc.coords[i];
      const oracle = ctx.getImageData(c.x, c.y, 1, 1).data;
      const r = out.results[i];
      if (r.r !== oracle[0] || r.g !== oracle[1] || r.b !== oracle[2] || r.a !== oracle[3]) {
        mismatches += 1;
        if (!firstBad) {
          firstBad = {
            index: i,
            x: c.x,
            y: c.y,
            got: [r.r, r.g, r.b, r.a],
            want: [oracle[0], oracle[1], oracle[2], oracle[3]],
          };
        }
      }
    }

    record(
      `真实 Canvas · ${sc.id}：${sc.coords.length} 个返回 RGBA 与画面逐点一致且保序`,
      mismatches === 0,
      mismatches === 0
        ? `全部一致；取样耗时 ${ms.toFixed(2)}ms`
        : `不一致 ${mismatches} 处，首处 ${JSON.stringify(firstBad)}`
    );

    const budget = checkBudget(out);
    record(
      `真实 Canvas · ${sc.id}：回读上限同时成立`,
      budget.ok,
      `调用 ${out.calls}/8（计数 ${counter.callCount}），面积 ${out.area}/96px（计数 ${counter.area}）`
    );
  }

  // 软件栅格化与浏览器实际渲染整帧比对（整数矩形 + source-over，预期仅可能有 ±1 舍入差）。
  const software = rasterizeScene(LAYERS, SIZE);
  const frame = ctx.getImageData(0, 0, SIZE, SIZE).data;
  let exactPixels = 0;
  let differingPixels = 0;
  let maxDelta = 0;
  for (let p = 0; p < software.length; p += 4) {
    let pixelExact = true;
    for (let k = 0; k < 4; k += 1) {
      const d = Math.abs(software[p + k] - frame[p + k]);
      if (d > maxDelta) maxDelta = d;
      if (d !== 0) pixelExact = false;
    }
    if (pixelExact) exactPixels += 1;
    else differingPixels += 1;
  }
  record(
    '真实 Canvas · 软件栅格与浏览器绘制整帧一致性（整数矩形，两层叠加时允许 8bit 舍入 ±2）',
    maxDelta <= 2,
    `完全一致像素 ${exactPixels}/${SIZE * SIZE}，差异像素 ${differingPixels}，最大通道差 ${maxDelta}`
  );

  return { checks, ctx };
}
