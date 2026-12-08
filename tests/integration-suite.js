// 浏览器集成测试：真实合成 PNG -> createImageBitmap -> FrameReader -> Canvas 像素。
// 仅由 tests/browser-tests.js 引入（Node 入口不加载本文件）。

import { BitmapRegistry } from '../src/core/bitmap-registry.js';
import {
  createLab,
  runScenario32,
  runScenario45Reverse,
  runNaiveComparison,
  sampleCanvasHexes,
} from '../src/lab/scenarios.js';
import { createSyntheticFrameSet, installBitmapProbe } from '../src/frames/synthetic-frames.js';
import { colorsClose } from '../src/frames/color.js';

function makeCanvas(width = 240, height = 160) {
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  return canvas;
}

async function settle(ms = 30) {
  await new Promise((resolve) => setTimeout(resolve, ms));
}

export function registerIntegrationTests(h) {
  const { test } = h;

  test('B01 合成输入：32 帧 PNG 颜色互不相同且可被真实解码为 ImageBitmap', async (assert) => {
    const frames = await createSyntheticFrameSet(32, { width: 160, height: 120 });
    try {
      assert.equal(frames.length, 32);
      const colors = new Set(frames.map((f) => f.color));
      assert.equal(colors.size, 32, '32 帧主色必须两两不同');
      for (const frame of frames) {
        assert.match(frame.color, /^#[0-9a-f]{6}$/, `帧 ${frame.index} 颜色格式`);
        assert.ok(frame.blob && frame.blob.size > 0, `帧 ${frame.index} PNG blob 非空`);
        assert.ok(frame.url.startsWith('blob:'), '使用同源 blob URL');
      }
      const bitmap = await globalThis.createImageBitmap(frames[7].blob);
      try {
        assert.equal(bitmap.width, 160);
        assert.equal(bitmap.height, 120);
      } finally {
        bitmap.close();
      }
    } finally {
      for (const frame of frames) URL.revokeObjectURL(frame.url);
    }
  });

  test('B02 场景A（真实栈）：连续跨过 32 帧 + 延迟乱序完成，末帧颜色正确且持有位图峰值<=2', async (assert) => {
    const probe = installBitmapProbe();
    const canvas = makeCanvas(240, 160);
    const registry = new BitmapRegistry({ label: 'B02' });
    const lab = await createLab({
      canvas,
      count: 32,
      registry,
      policy: { kind: 'timed', seed: 20261209, minDelay: 12, maxDelay: 80 },
    });
    try {
      const report = await runScenario32(lab);

      assert.equal(report.scenario, 'sweep-32-timed-late');
      assert.equal(report.expectedIndex, 31);
      assert.equal(report.currentIndex, 31, '最终当前帧必须是第 32 帧');
      assert.ok(report.allSamplesMatch, `四角采样应全部等于 ${report.expectedColor}，实际 ${report.paintedSamples.join(',')}`);
      assert.ok(report.navigationWins, '最后画布颜色必须属于最后一次定位');
      assert.ok(report.memoryOk, `内存不变量失败：live=${report.memory.liveHeld} peak=${report.memory.peakHeld}`);
      assert.ok(report.memory.peakHeld <= 2, `峰值持有 ${report.memory.peakHeld} > 2`);
      assert.equal(report.memory.liveHeld, 1, '结束时应只保留末帧 1 张');
      assert.equal(report.memory.created, 32);
      assert.equal(report.memory.closed, 31, '31 张迟到位图必须全部释放');
      assert.equal(report.memory.staleClosed, 31);
      assert.equal(report.stats.commits, 1, '突发跨越中只有最后定位的解码提交一次');

      // 与 ImageBitmap 原生生命周期探针交叉验证。
      assert.ok(probe.available, '浏览器支持 createImageBitmap');
      assert.equal(probe.created, 32, '原生探针创建数应为 32');
      assert.equal(probe.closed, 31, '原生 close 数应为 31');
      assert.equal(probe.live, 1, '原生存活位图应为 1');

      assert.ok(report.pass, '场景 A 报告必须 pass');
    } finally {
      await lab.dispose();
      probe.restore();
    }
  });

  test('B03 场景B（真实栈）：45 帧逆序完成 44→0，迟到帧不改画面且 44 张全部释放', async (assert) => {
    const probe = installBitmapProbe();
    const canvas = makeCanvas(240, 160);
    const registry = new BitmapRegistry({ label: 'B03' });
    const lab = await createLab({
      canvas,
      count: 45,
      registry,
      policy: { kind: 'manual-queue' },
    });
    try {
      const report = await runScenario45Reverse(lab);

      assert.deepEqual(
        report.completionOrder,
        Array.from({ length: 45 }, (_, k) => 44 - k),
        '必须真实执行颠倒完成顺序 44..0（防止测试空转）'
      );
      assert.equal(report.completionReversed, true);
      assert.equal(report.currentIndex, 44);
      assert.ok(report.allSamplesMatch, `最终像素应为帧45颜色 ${report.expectedColor}，实际 ${report.paintedSamples.join(',')}`);
      assert.ok(report.navigationWins);
      assert.ok(report.memoryOk, `内存不变量失败：live=${report.memory.liveHeld} peak=${report.memory.peakHeld}`);
      assert.equal(report.memory.peakHeld, 2, '逆序完成时 当前+1 张迟到瞬态 峰值应为 2');
      assert.equal(report.memory.liveHeld, 1);
      assert.equal(report.memory.created, 45);
      assert.equal(report.memory.closed, 44);
      assert.equal(report.memory.staleClosed, 44);
      assert.equal(report.stats.commits, 1);

      assert.equal(probe.created, 45);
      assert.equal(probe.closed, 44);
      assert.equal(probe.live, 1);
      assert.ok(report.pass);
    } finally {
      await lab.dispose();
      probe.restore();
    }
  });

  test('B04 正常交互：逐帧定位并排空解码队列，每步颜色正确且走预取提升，账本峰值<=2', async (assert) => {
    const canvas = makeCanvas(240, 160);
    const registry = new BitmapRegistry({ label: 'B04' });
    const lab = await createLab({
      canvas,
      count: 12,
      registry,
      policy: { kind: 'manual-queue' },
    });
    try {
      for (let i = 0; i < 12; i += 1) {
        // 发起定位（首个迭代产生解码任务；后续迭代命中上一轮已就绪的预取）。
        const gotoPromise = lab.reader.goto(i);
        // 排空队列：当前定位任务 + 提交后自动入队的相邻帧预取都会被真实解码。
        await lab.decoder.drainQueue('fifo');
        const result = await gotoPromise;
        assert.equal(result.committed, true, `第 ${i} 帧应提交`);
        if (i > 0) {
          assert.equal(result.source, 'prefetch', `第 ${i} 步应通过预取提升（实际 ${result.source}）`);
        }
        const samples = sampleCanvasHexes(canvas);
        const expected = lab.frames[i].color;
        const matched = samples.every((s) => colorsClose(s.hex, expected, 4));
        assert.ok(
          matched,
          `步进至帧 ${i} 时四角采样 ${samples.map((s) => s.hex).join(',')} 应等于 ${expected}`
        );
        assert.ok(registry.peakLive <= 2, `步进帧 ${i} 时峰值 ${registry.peakLive} 超限`);
        assert.ok(registry.liveCount <= 2, `步进帧 ${i} 后持有 ${registry.liveCount} 超限`);
      }
      await lab.reader.whenIdle({ timeoutMs: 10000 });
      await settle(20);
      assert.equal(lab.reader.current.index, 11);
      assert.ok(registry.peakLive <= 2);
      assert.ok(registry.liveCount <= 2);
      // 协作式队列下没有重复解码：12 帧各产出 1 张；每次预取提升时
      // 旧当前帧被 close，结束时只剩帧 12 一张，过程峰值恰为 2。
      assert.equal(registry.createdCount, 12);
      assert.equal(registry.closedCount, 11);
      assert.equal(registry.liveCount, 1);
      assert.equal(registry.peakLive, 2);
    } finally {
      await lab.dispose();
    }
  });

  test('B05 真实位图基线对照：朴素实现 32-FIFO 颜色正确但滞留 32；45-逆序画面被覆盖且滞留 45', async (assert) => {
    const canvas32 = makeCanvas(192, 128);
    const cmp32 = await runNaiveComparison(canvas32, 32, 'fifo');
    try {
      const r32 = cmp32.report;
      assert.equal(r32.navigationWins, true, 'FIFO 最后完成帧=最后定位帧，颜色应正确');
      assert.ok(r32.allSamplesMatch);
      assert.equal(r32.memory.liveHeld, 32, '朴素实现应滞留全部 32 张真实位图');
      assert.equal(r32.memory.closed, 0);
      assert.equal(r32.pass, false, '对照报告的总判据必须为 false（内存不达标）');
    } finally {
      cmp32.lab.reader.releaseAll('test-cleanup');
      await cmp32.lab.dispose();
    }

    const canvas45 = makeCanvas(192, 128);
    const cmp45 = await runNaiveComparison(canvas45, 45, 'reverse');
    try {
      const r45 = cmp45.report;
      assert.deepEqual(r45.completionOrder, Array.from({ length: 45 }, (_, k) => 44 - k));
      assert.equal(r45.currentIndex, 0, '逆序最后完成的帧 0 占据朴素画布');
      assert.equal(r45.navigationWins, false, '朴素实现必须复现“迟到帧改变最终画面”');
      assert.ok(!r45.allSamplesMatch, '画布颜色应是帧 0 而非帧 44');
      assert.equal(r45.memory.liveHeld, 45, '朴素实现应滞留全部 45 张');
      assert.equal(r45.pass, false);
    } finally {
      cmp45.lab.reader.releaseAll('test-cleanup');
      await cmp45.lab.dispose();
    }
  });
}
