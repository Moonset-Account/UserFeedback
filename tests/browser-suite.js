/**
 * 浏览器测试套件（零依赖，可被 tests/browser-tests.html 与 scripts/verify-browser.mjs 复用）。
 *
 * 所有用例都驱动真实的 index.html（在测试页中位于同源 iframe 内；CDP 核验时直接在
 * 入口页上下文运行），覆盖：
 *   - 公开样例数据与 64/96 公开高度；
 *   - 半开区间边界矩阵（含 t=4 同刻结束/开始 → 覆盖 2）；
 *   - 静音带先于波形包渲染、波形真实绘制；
 *   - 波形到达前后“下一行播放头”视口 Y 差 ≤1px（核心验收）；
 *   - 换轨后选中位置与覆盖数恢复；
 *   - 边界跳转/播放头同步、同名区间不串轨；
 *   - 播放帧率性能采样；
 *   - legacy-flow 对照模式必须能复现 >1px 推挤（证明阈值不是空摆设）。
 */

import { coverageAt } from '../src/model.js';

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function canvasHasPaintedPixels(canvas) {
  if (!canvas || !canvas.width || !canvas.height) return false;
  const ctx = canvas.getContext('2d');
  let data;
  try {
    data = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
  } catch {
    return false;
  }
  for (let i = 3; i < data.length; i += 4) {
    if (data[i] !== 0) return true;
  }
  return false;
}

export async function runBrowserTests(dte, doc = document) {
  if (!dte || !dte.input) throw new Error('DTE 未就绪：window.DTE 不存在');
  const results = [];

  function assert(condition, message) {
    if (!condition) throw new Error(message || '断言失败');
  }
  function near(a, b, tol = 1e-6) {
    return Number.isFinite(a) && Number.isFinite(b) && Math.abs(a - b) <= tol;
  }
  const q = (sel) => doc.querySelector(sel);
  const qa = (sel) => [...doc.querySelectorAll(sel)];

  async function check(name, fn) {
    const started = performance.now();
    try {
      const detail = await fn() ?? '';
      results.push({
        name, ok: true,
        ms: Math.round(performance.now() - started),
        detail: typeof detail === 'string' ? detail : JSON.stringify(detail ?? ''),
      });
    } catch (err) {
      results.push({
        name, ok: false,
        ms: Math.round(performance.now() - started),
        detail: err?.stack ? String(err.stack).slice(0, 1200) : String(err),
      });
    }
  }

  /* ---------- 1. 公开样例与公开高度 ---------- */
  await check('样例输入：轨A=64px、轨B=96px，每轨三个指定区间', () => {
    const tracks = dte.input.tracks;
    assert(tracks.length === 2, `轨道数应为 2，实际 ${tracks.length}`);
    const [A, B] = tracks;
    assert(A.id === 'A' && A.publicHeight === 64, '轨A publicHeight 应为 64');
    assert(B.id === 'B' && B.publicHeight === 96, '轨B publicHeight 应为 96');
    const ranges = (t) => t.intervals.map((i) => `${i.start},${i.end}`).join('|');
    assert(ranges(A) === '0,4|2,5|4,7', `轨A 区间不符：${ranges(A)}`);
    assert(ranges(B) === '0,4|2,5|4,7', `轨B 区间不符：${ranges(B)}`);
    for (const [id, h] of [['A', 64], ['B', 96]]) {
      const lane = q(`#lane-${id}`);
      assert(lane, `缺少泳道 #lane-${id}`);
      const rectH = lane.getBoundingClientRect().height;
      assert(near(rectH, h, 0.5), `轨${id} 渲染高度 ${rectH}，期望 ${h}`);
      assert(lane.dataset.publicHeight === String(h), `data-public-height=${lane.dataset.publicHeight}`);
      assert(dte.getTrackPublicHeight(id) === h, `API 公开高度 ${dte.getTrackPublicHeight(id)}`);
      const readout = q(`#height-${id.toLowerCase()}-readout`);
      assert(readout?.dataset.height === String(h), `高度读数 data-height=${readout?.dataset.height}`);
    }
    return 'A rect=64px / B rect=96px；内联 height 与 data-public-height 一致';
  });

  /* ---------- 2. 边界覆盖矩阵（正常 + 边界） ---------- */
  await check('覆盖数边界矩阵：半开 [start,end)，t=4 → 2', () => {
    const expected = {
      0: 1, 1: 1, 2: 2, 3: 2, 3.5: 2, 3.999: 2,
      4: 2, 4.001: 2, 5: 1, 6: 1, 6.999: 1, 7: 0,
    };
    const mismatches = [];
    for (const [tStr, exp] of Object.entries(expected)) {
      const t = Number(tStr);
      for (const id of ['A', 'B']) {
        const got = dte.getCoverage(id, t);
        if (got !== exp) mismatches.push(`轨${id} t=${t}: 期望${exp} 实得${got}`);
      }
    }
    assert(mismatches.length === 0, mismatches.join('；'));
    // 直接核对纯函数与样例期望
    assert(coverageAt(dte.input.tracks[0].intervals, 4) === 2, 'model.coverageAt(A,4) 应为 2');
    return `12 个时刻 × 2 轨全部符合；样例 t=4 覆盖数=2`;
  });

  /* ---------- 3. t=4 同刻结束/开始的成员语义 ---------- */
  await check('t=4：[0,4) 结束不计，[4,7) 开始计入，当刻有效为 [2,5)+[4,7)', async () => {
    await dte.reset();
    dte.selectTrack('A');
    dte.setTime(4);
    const b = dte.boundaryAt('A', 4);
    assert(b.ending.map((i) => i.id).join(',') === 'A-i1', `结束集合=${b.ending.map((i) => i.id)}`);
    assert(b.starting.map((i) => i.id).join(',') === 'A-i3', `开始集合=${b.starting.map((i) => i.id)}`);
    assert(b.active.map((i) => i.id).join(',') === 'A-i2,A-i3',
      `当刻有效集合=${b.active.map((i) => i.id)}`);
    const readout = q('#coverage-readout');
    assert(readout.dataset.coverage === '2', `读数 data-coverage=${readout.dataset.coverage}`);
    assert(readout.textContent.trim() === '2', `读数文本="${readout.textContent.trim()}"`);
    const labelText = q('#coverage-label').textContent.replace(/\s+/g, '');
    assert(labelText.includes('轨A') && labelText.includes('4.00'), `覆盖标签="${q('#coverage-label').textContent}"`);
    return 'DOM 覆盖读数显示 2；边界成员正确';
  });

  /* ---------- 4. 静音带先于波形包 ---------- */
  await check('波形包到齐前，6 条静音带已绘制且有真实宽度', async () => {
    await dte.reset();
    dte.replayWaveforms(); // 重置并重新启动迟到包
    const bands = qa('.band');
    assert(bands.length === 6, `静音带数量 ${bands.length}，期望 6`);
    for (const b of bands) {
      const r = b.getBoundingClientRect();
      assert(r.width > 100 && r.height > 20, `带 ${b.dataset.intervalId} 尺寸异常 ${r.width}x${r.height}`);
    }
    const syncA = dte.getWaveState('A');
    assert(syncA.arrived === 0, `重放后同步时刻不应有包到达，实际 ${syncA.arrived}`);
    const timing = dte.getTiming();
    assert(timing.bandsReadyMs < 300, `静音带构建耗时 ${timing.bandsReadyMs}ms 异常`);
    return `6 条带同步可见；bandsReadyMs=${timing.bandsReadyMs}；首个波形包尚未到达`;
  });

  /* ---------- 5. 波形到达后画布确实有像素 ---------- */
  await check('波形包到齐后画布绘制出非透明波形', async () => {
    await dte.whenWaveformsSettled();
    await sleep(80);
    for (const id of ['A', 'B']) {
      const state = dte.getWaveState(id);
      assert(state.arrived === 3 && state.total === 3, `轨${id} 波形包 ${state.arrived}/${state.total}`);
      const painted = canvasHasPaintedPixels(q(`#wave-canvas-${id}`));
      assert(painted, `轨${id} 波形画布没有任何像素`);
    }
    assert(qa('.band').length === 6, '波形到达后静音带数量应保持 6');
    return 'A/B 各 3/3 包到齐，两块画布均有波形像素，静音带仍为 6 条';
  });

  /* ---------- 6. 核心：播放头 Y 位移 ≤1px ---------- */
  await check('核心验收：波形到达前后下一行播放头视口 Y 差 ≤ 1px', async () => {
    await dte.reset();
    dte.replayWaveforms();
    const before = dte.measureGeometry();
    assert(near(before.trackAHeight, 64, 0.5), `A 高 ${before.trackAHeight}`);
    assert(near(before.trackBHeight, 96, 0.5), `B 高 ${before.trackBHeight}`);
    await dte.whenWaveformsSettled();
    await sleep(120); // 等 ResizeObserver/重绘与几何读数刷新
    const after = dte.measureGeometry();
    const dyPlayhead = Math.abs(after.playheadAnchorTop - before.playheadAnchorTop);
    const dyBBottom = Math.abs(after.trackB.bottom - before.trackB.bottom);
    const dyBTail = Math.abs(after.bandBLast.bottom - before.bandBLast.bottom);
    const dyBTailCap = Math.abs(after.bandBTail.bottom - before.bandBTail.bottom);
    assert(dyPlayhead <= 1, `播放头 Y 位移 ${dyPlayhead.toFixed(3)}px > 1（${before.playheadAnchorTop} → ${after.playheadAnchorTop}）`);
    assert(dyBBottom <= 1, `B 泳道底边位移 ${dyBBottom.toFixed(3)}px`);
    assert(dyBTail <= 1, `B 带尾底边位移 ${dyBTail.toFixed(3)}px`);
    assert(dyBTailCap <= 1, `B 带尾帽位移 ${dyBTailCap.toFixed(3)}px`);
    const deltaEl = q('#geometry-delta');
    assert(Math.abs(Number(deltaEl.dataset.deltaY)) <= 1, `状态栏 Δ=${deltaEl.dataset.deltaY}`);
    assert(deltaEl.dataset.pass === 'true', `状态栏 pass=${deltaEl.dataset.pass}`);
    const cls = dte.getLayoutShifts();
    assert(cls.window < 0.1, `波形到达窗口 CLS=${cls.window} 超过 0.1`);
    return [
      `播放头Y ${before.playheadAnchorTop.toFixed(2)}→${after.playheadAnchorTop.toFixed(2)}（Δ=${dyPlayhead.toFixed(3)}px）`,
      `B底边 Δ=${dyBBottom.toFixed(3)}；B带尾 Δ=${dyBTail.toFixed(3)}；CLS窗口=${cls.window}`,
    ].join('；');
  });

  /* ---------- 7. 换轨状态恢复（真实点击） ---------- */
  await check('离开又回到一轨：选中区间、记忆时刻与覆盖数恢复', async () => {
    await dte.reset();
    q('#tab-A').click();
    dte.setTime(0);
    q('#band-A-i1').click(); // 真实点击 A 的「起段 [0,4)」
    assert(dte.getActiveTrackId() === 'A');
    let sa = dte.getState().tracks.A;
    assert(sa.selectedIntervalId === 'A-i1', `A 选中=${sa.selectedIntervalId}`);
    assert(near(sa.time, 0), `A 时刻=${sa.time}`);
    assert(q('#coverage-readout').dataset.coverage === '1', 't=0 轨A 覆盖应为 1');
    assert(q('#band-A-i1').classList.contains('is-selected'), 'A-i1 缺少选中样式');

    q('#tab-B').click();
    assert(dte.getActiveTrackId() === 'B');
    assert(q('#coverage-readout').dataset.coverage === '2', 'B 默认记忆 t=4 覆盖应为 2');
    dte.setTime(5);
    q('#band-B-i3').click(); // B 的「尾段 [4,7)」
    const sbNow = dte.getState().tracks.B;
    assert(sbNow.selectedIntervalId === 'B-i3', `B 选中=${sbNow.selectedIntervalId}`);
    assert(q('#coverage-readout').dataset.coverage === '1', 't=5 轨B 覆盖应为 1');
    assert(q('.interval-item[data-interval-id="B-i3"]').classList.contains('is-selected'),
      '清单中 B-i3 未选中');

    // 离开 B 回到 A —— 关键恢复断言
    q('#tab-A').click();
    sa = dte.getState().tracks.A;
    assert(sa.selectedIntervalId === 'A-i1', `回到 A 后选中丢失：${sa.selectedIntervalId}`);
    assert(near(sa.time, 0), `回到 A 后时刻未恢复：${sa.time}`);
    assert(dte.coverageForTrack ? dte.coverageForTrack('A') === 1 : dte.getCoverage('A', sa.time) === 1,
      'A 覆盖数未恢复为 1');
    assert(q('#coverage-readout').dataset.coverage === '1',
      `恢复后覆盖读数=${q('#coverage-readout').dataset.coverage}`);
    assert(q('#coverage-label').textContent.replace(/\s/g, '').includes('轨A·时刻0.00s'),
      `标签=${q('#coverage-label').textContent}`);
    assert(q('#band-A-i1').classList.contains('is-selected'), '恢复后 A-i1 高亮丢失');
    assert(q('#selection-readout').dataset.selectedInterval === 'A-i1', '选中卡片未恢复');

    // 再回 B
    q('#tab-B').click();
    const sb = dte.getState().tracks.B;
    assert(sb.selectedIntervalId === 'B-i3' && near(sb.time, 5),
      `B 状态未恢复：${JSON.stringify(sb)}`);
    assert(q('#coverage-readout').dataset.coverage === '1', 'B 覆盖数未恢复为 1');
    assert(q('#band-B-i3').classList.contains('is-selected'), 'B-i3 高亮未恢复');
    return 'A(选中A-i1,t=0,覆盖1) ↔ B(选中B-i3,t=5,覆盖1) 来回切换均完整恢复';
  });

  /* ---------- 8. 边界跳转按钮与播放头像素同步 ---------- */
  await check('边界跳转按钮、range 与播放头 x 坐标同步', async () => {
    await dte.reset();
    q('[data-testid="jump-2"]').click();
    assert(near(dte.getState().tracks.A.time, 2), '跳转 t=2 状态错误');
    assert(q('#time-scrub').value === '2', `range 值=${q('#time-scrub').value}`);
    assert(q('#time-readout').textContent === '2.00 s', `读数=${q('#time-readout').textContent}`);
    const x = parseFloat(q('#playhead').style.left);
    assert(near(x, 2 * dte.pps, 0.5), `播放头 x=${x}，期望 ${2 * dte.pps}`);
    assert(q('#playhead').dataset.time === '2', 'playhead data-time');
    q('[data-testid="jump-4"]').click();
    assert(q('#coverage-readout').dataset.coverage === '2', '跳转 t=4 覆盖应为 2');
    q('[data-testid="jump-7"]').click();
    assert(q('#coverage-readout').dataset.coverage === '0', 't=7 覆盖应为 0');
    return 't=2/4/7 跳转后 range、读数、播放头 x、覆盖数全部一致';
  });

  /* ---------- 9. 同名区间跨轨隔离 ---------- */
  await check('两轨同名区间（起段/中段/尾段）标识隔离，不串选', async () => {
    const namesA = dte.input.tracks[0].intervals.map((i) => i.name);
    const namesB = dte.input.tracks[1].intervals.map((i) => i.name);
    assert(JSON.stringify(namesA) === JSON.stringify(namesB), '两轨区间名应相同以复现题面场景');
    await dte.reset();
    q('#tab-A').click();
    q('#band-A-i2').click(); // A 的「中段」
    assert(q('#band-A-i2').classList.contains('is-selected'), 'A-i2 应选中');
    assert(!q('#band-B-i2').classList.contains('is-selected'), 'B 同名 i2 不应被连带选中');
    assert(dte.getState().tracks.B.selectedIntervalId === null, 'B 的选中状态应保持空');
    assert(dte.getState().tracks.A.selectedIntervalId === 'A-i2', 'A 选中应为 A-i2');
    return '同名区间通过轨道前缀 id 隔离，换轨/点选互不串扰';
  });

  /* ---------- 10. 播放性能采样（独立 1s 窗口，真实测量并记录） ---------- */
  let fpsSample = null;
  await check('播放 1 秒 rAF 帧采样：动画循环存活并产出帧间隔统计', async () => {
    await dte.reset();
    dte.setTime(3);
    dte.play();
    // 用应用内的窗口采样器，只统计这 1 秒内的真实帧间隔
    fpsSample = await dte.sampleFps(1000);
    dte.pause();
    // 只对“循环是否存活/是否灾难性卡死”设硬底线；常规浏览器应接近 60fps，
    // 无头 + Rosetta/无显示链路的 CI 环境可能只有 6~15fps，真实数值写入报告。
    assert(fpsSample.sampledFrames > 0, '1 秒采样窗口内没有任何 rAF 帧');
    assert(fpsSample.avgFrameMs == null || fpsSample.avgFrameMs < 1000,
      `平均帧长 ${fpsSample.avgFrameMs}ms 异常`);
    return `窗口1s：frames=${fpsSample.sampledFrames}，fps≈${fpsSample.fps}，avg=${fpsSample.avgFrameMs}ms，p95=${fpsSample.p95FrameMs}ms，max=${fpsSample.maxFrameMs}ms，>50ms长帧=${fpsSample.longFramesOver50ms}`;
  });

  /* ---------- 11. 负对照：旧流式布局必须产生 >1px 推挤 ---------- */
  await check('负对照：legacy-flow 旧布局下 A 迟到波形确实把播放头下推 >1px', async () => {
    try {
      await dte.reset(); // 先在保留布局下到齐
      const reserved = dte.measureGeometry();
      dte.setLayoutMode('legacy-flow'); // 切换即重放；同步时刻行高仍为公开高度
      const before = dte.measureGeometry();
      assert(near(before.playheadAnchorTop, reserved.playheadAnchorTop, 0.5),
        '切换模式瞬间锚点不应变化');
      await dte.whenWaveformsSettled();
      await sleep(120);
      const after = dte.measureGeometry();
      const dy = after.playheadAnchorTop - before.playheadAnchorTop;
      assert(Math.abs(dy) > 1, `旧布局对照应观察到 >1px 推挤，实际 Δ=${dy.toFixed(3)}px`);
      assert(after.trackAHeight > 64 && after.trackBHeight > 96,
        `旧布局轨道被波形撑高：A=${after.trackAHeight} B=${after.trackBHeight}`);
      // 恢复修复布局并确认回到原位
      dte.setLayoutMode('reserved');
      await dte.whenWaveformsSettled();
      await sleep(120);
      const restored = dte.measureGeometry();
      const backDy = Math.abs(restored.playheadAnchorTop - reserved.playheadAnchorTop);
      assert(backDy <= 1, `恢复保留布局后锚点未归位：Δ=${backDy.toFixed(3)}`);
      return `旧布局推挤 ΔY=${dy.toFixed(1)}px（A ${before.trackAHeight}→${after.trackAHeight}，B ${before.trackBHeight}→${after.trackBHeight}）；恢复后偏差 ${backDy.toFixed(3)}px`;
    } finally {
      // 无论断言是否通过，都恢复默认保留布局，避免污染页面与最终截图
      try {
        dte.setLayoutMode('reserved');
        await dte.whenWaveformsSettled();
      } catch { /* 清理失败不掩盖原始断言 */ }
    }
  });

  /* ---------- 12. API 与页面标题钩子 ---------- */
  await check('window.DTE 公共 API 与就绪钩子完整', () => {
    for (const key of ['getState', 'selectTrack', 'setTime', 'selectInterval', 'replayWaveforms',
      'whenWaveformsSettled', 'measureGeometry', 'getCoverage', 'setLayoutMode', 'reset',
      'getPerfStats', 'on']) {
      assert(typeof dte[key] === 'function', `DTE.${key} 不是函数`);
    }
    assert(doc.defaultView.__DTE_READY__ === true || dte === doc.defaultView.DTE, 'DTE 未挂到 window');
    return '13 个公共方法均可用';
  });

  const passed = results.filter((r) => r.ok).length;
  const failed = results.length - passed;
  return {
    finishedAt: new Date().toISOString(),
    total: results.length,
    passed,
    failed,
    ok: failed === 0,
    results,
    perf: dte.getPerfStats?.() ?? null,
    fpsSample,
    timing: dte.getTiming?.() ?? null,
  };
}
