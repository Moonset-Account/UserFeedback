/*
 * selftest.js — 浏览器内置自检：与 Node 测试共用 RedactCore，
 * 在页面内构造合成图像与合成标记，逐像素核验导出结果。
 */
window.SelfTest = (function () {
  'use strict';

  function run() {
    const R = window.RedactCore;
    const FILL = [255, 0, 255, 255];
    const lines = [];
    let pass = 0, fail = 0;

    function check(name, fn) {
      try {
        fn();
        pass++;
        lines.push('PASS  ' + name);
      } catch (e) {
        fail++;
        lines.push('FAIL  ' + name + ' :: ' + e.message);
      }
    }
    function eq(actual, expected, msg) {
      if (actual !== expected) throw new Error(msg + '（期望 ' + expected + '，实际 ' + actual + '）');
    }

    // 1. 题面用例：1.25 倍、32 个边落像素中点的标记
    check('1.25 倍 / 32 个标记：0 漏遮 0 误伤', function () {
      const px = 0.8;
      const rects = [];
      for (let r = 0; r < 3; r++) {
        for (let c = 0; c < 10; c++) {
          const i0 = c * 5, j0 = r * 5;
          rects.push({ x0: i0 * px + 0.4, y0: j0 * px + 0.4, x1: (i0 + 2) * px + 0.4, y1: (j0 + 2) * px + 0.4 });
        }
      }
      rects.push({ x0: 0.4, y0: 20 * px + 0.4, x1: px + 0.4, y1: 21 * px + 0.4 });
      rects.push({ x0: 5 * px + 0.4, y0: 20 * px + 0.4, x1: 6 * px + 0.4, y1: 21 * px + 0.4 });
      const img = R.makeTestImage(200, 150);
      const out = R.applyRedaction(img, rects, 1.25, FILL);
      const v = R.verifyRedaction(img, out, rects, 1.25, FILL);
      eq(v.leakedCount, 0, '漏遮');
      eq(v.corruptedCount, 0, '误伤');
    });

    // 2. 边界：贴边零面积不遮盖
    check('贴边零面积相交不遮盖相邻像素', function () {
      const rect = { x0: 0, y0: 0, x1: 0.8, y1: 0.8 };
      const range = R.coveredPixelRange(rect, 1.25);
      eq(JSON.stringify(range), JSON.stringify({ x0: 0, y0: 0, x1: 0, y1: 0 }), '区间');
    });

    // 3. 零面积矩形不遮盖
    check('零面积矩形（点/线）不遮盖任何像素', function () {
      eq(R.coveredPixelRange({ x0: 2, y0: 2, x1: 2, y1: 5 }, 1.25), null, '竖线');
      eq(R.coveredPixelRange({ x0: 2, y0: 2, x1: 2, y1: 2 }, 1.5), null, '点');
    });

    // 4. 相邻矩形无缝
    check('相邻矩形共享边：并集无缝', function () {
      const img = R.makeTestImage(32, 16);
      const a = { x0: 0.8, y0: 0.8, x1: 1.6, y1: 1.6 };
      const b = { x0: 1.6, y0: 0.8, x1: 2.4, y1: 1.6 };
      const out = R.applyRedaction(img, [a, b], 1.25, FILL);
      const v = R.verifyRedaction(img, out, [a, b], 1.25, FILL);
      eq(v.leakedCount + v.corruptedCount, 0, '相邻并集');
    });

    // 5. 改变倍率与排列后逐像素核对
    check('倍率 {1, 1.25, 1.5} × 3 种排列：全部 0 漏遮 0 误伤', function () {
      for (const scale of [1, 1.25, 1.5]) {
        for (const seed of [11, 222, 3333]) {
          const rects = R.makeClusteredRects(seed, 32, 160, 120);
          const img = R.makeTestImage(Math.round(160 * scale), Math.round(120 * scale));
          const out = R.applyRedaction(img, rects, scale, FILL);
          const v = R.verifyRedaction(img, out, rects, scale, FILL);
          eq(v.leakedCount, 0, 'scale=' + scale + ' seed=' + seed + ' 漏遮');
          eq(v.corruptedCount, 0, 'scale=' + scale + ' seed=' + seed + ' 误伤');
        }
      }
    });

    lines.push('通过 ' + pass + ' 项，失败 ' + fail + ' 项');
    return { lines: lines, pass: pass, fail: fail };
  }

  return { run: run };
})();
