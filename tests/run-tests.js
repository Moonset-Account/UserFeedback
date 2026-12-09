/*
 * run-tests.js — 纯 Node 测试（无第三方依赖，不联网）。
 * 运行：node tests/run-tests.js
 *
 * 覆盖：
 *  1. 谓词与区间实现交叉一致性（随机性质测试）
 *  2. 边界条件：贴边零面积、零面积矩形、子像素矩形、越界裁剪、相邻无缝、重叠
 *  3. 题面复现：1.25 倍、32 个标记，典型取整实现漏遮 248 像素；本实现 0 漏遮 0 误伤
 *  4. 改变倍率（1 / 1.25 / 1.5）与排列（多种子）后逐像素核对
 *  5. 性能：800×600 图 + 5000 矩形
 *  6. 数据最小化：应用源码无网络 / 存储 / 外部资源
 */
'use strict';

const fs = require('fs');
const path = require('path');
const R = require(path.join(__dirname, '..', 'src', 'redact-core.js'));

const FILL = [255, 0, 255, 255]; // 测试图 r 通道最大 254，遮盖色不可能自然出现

let passed = 0, failed = 0;
function test(name, fn) {
  try {
    fn();
    passed++;
    console.log('ok      - ' + name);
  } catch (e) {
    failed++;
    console.log('NOT OK  - ' + name + '\n          ' + String(e.message).split('\n').join('\n          '));
  }
}
function assert(cond, msg) { if (!cond) throw new Error(msg); }
function eq(actual, expected, msg) {
  if (actual !== expected) throw new Error(msg + '（期望 ' + expected + '，实际 ' + actual + '）');
}

/* ---------- 错误实现参照（仅用于测试，证明核验能抓住两类典型错误） ---------- */

// 典型错误 A：只遮盖“完全落入”矩形的物理像素（边缘半像素被漏掉）
function naiveFullyInside(image, rects, scale, fill) {
  const spec = R.scaleSpec(scale);
  const p = spec.p, q = spec.q;
  const w = image.width, h = image.height;
  const out = new Uint8ClampedArray(image.data);
  for (const rect of rects) {
    const iMin = Math.ceil((rect.x0 * p - R.EPS) / q);
    const iMax = Math.floor((rect.x1 * p + R.EPS) / q) - 1;
    const jMin = Math.ceil((rect.y0 * p - R.EPS) / q);
    const jMax = Math.floor((rect.y1 * p + R.EPS) / q) - 1;
    for (let y = Math.max(0, jMin); y <= Math.min(h - 1, jMax); y++) {
      for (let x = Math.max(0, iMin); x <= Math.min(w - 1, iMax); x++) {
        const idx = (y * w + x) * 4;
        out[idx] = fill[0]; out[idx + 1] = fill[1];
        out[idx + 2] = fill[2]; out[idx + 3] = fill[3];
      }
    }
  }
  return { width: w, height: h, data: out };
}

// 典型错误 B：保险起见把所有标记的外接矩形整体涂掉（误伤公开像素）
function naiveBoundingBox(image, rects, scale, fill) {
  if (rects.length === 0) return { width: image.width, height: image.height, data: new Uint8ClampedArray(image.data) };
  const box = {
    x0: Math.min.apply(null, rects.map(r => r.x0)),
    y0: Math.min.apply(null, rects.map(r => r.y0)),
    x1: Math.max.apply(null, rects.map(r => r.x1)),
    y1: Math.max.apply(null, rects.map(r => r.y1)),
  };
  return R.applyRedaction(image, [box], scale, fill);
}

/* ---------- 1. 谓词与区间交叉一致性 ---------- */
test('coveredPixelRange 与 pixelIntersectsRect 暴力枚举一致（3 倍率 × 200 随机矩形）', () => {
  const rnd = R.mulberry32(20261209);
  for (const scale of [1, 1.25, 1.5]) {
    for (let k = 0; k < 200; k++) {
      const x0 = (rnd() - 0.2) * 40, y0 = (rnd() - 0.2) * 40;
      const rect = { x0: x0, y0: y0, x1: x0 + rnd() * 12, y1: y0 + rnd() * 12 };
      const range = R.coveredPixelRange(rect, scale);
      // 在矩形周边 ±2 像素范围内暴力枚举
      const spec = R.scaleSpec(scale);
      const lo = Math.floor((Math.min(rect.x0, rect.x1) * spec.p) / spec.q) - 2;
      const hi = Math.ceil((Math.max(rect.x0, rect.x1) * spec.p) / spec.q) + 2;
      const loY = Math.floor((Math.min(rect.y0, rect.y1) * spec.p) / spec.q) - 2;
      const hiY = Math.ceil((Math.max(rect.y0, rect.y1) * spec.p) / spec.q) + 2;
      const brute = [];
      for (let y = loY; y <= hiY; y++) {
        for (let x = lo; x <= hi; x++) {
          if (R.pixelIntersectsRect(x, y, rect, scale)) brute.push(x + ',' + y);
        }
      }
      const fromRange = [];
      if (range) {
        for (let y = range.y0; y <= range.y1; y++) {
          for (let x = range.x0; x <= range.x1; x++) fromRange.push(x + ',' + y);
        }
      }
      eq(fromRange.join('|'), brute.join('|'),
        'scale=' + scale + ' rect=' + JSON.stringify(rect) + ' 区间与暴力结果不一致');
    }
  }
});

/* ---------- 2. 边界条件 ---------- */
test('像素边界对齐的矩形恰好遮盖对应像素（1.25 倍）', () => {
  // 像素 (1,1) 覆盖 CSS [0.8,1.6)×[0.8,1.6)
  const rect = { x0: 0.8, y0: 0.8, x1: 1.6, y1: 1.6 };
  const range = R.coveredPixelRange(rect, 1.25);
  eq(JSON.stringify(range), JSON.stringify({ x0: 1, y0: 1, x1: 1, y1: 1 }), '应只覆盖像素 (1,1)');
});

test('边贴边零面积相交不遮盖相邻像素', () => {
  // 矩形右边界恰好落在像素 1 的左边界上：像素 1 相交面积为 0，不得遮盖
  const rect = { x0: 0, y0: 0, x1: 0.8, y1: 0.8 };
  const range = R.coveredPixelRange(rect, 1.25);
  eq(JSON.stringify(range), JSON.stringify({ x0: 0, y0: 0, x1: 0, y1: 0 }), '应只覆盖像素 (0,0)');
  assert(!R.pixelIntersectsRect(1, 0, rect, 1.25), '像素 (1,0) 相交面积为 0，不应判定相交');
  assert(!R.pixelIntersectsRect(0, 1, rect, 1.25), '像素 (0,1) 相交面积为 0，不应判定相交');
});

test('零面积矩形（点 / 线）不遮盖任何像素', () => {
  eq(R.coveredPixelRange({ x0: 2.0, y0: 2.0, x1: 2.0, y1: 5.0 }, 1.25), null, '竖线应无遮盖');
  eq(R.coveredPixelRange({ x0: 2.0, y0: 2.0, x1: 5.0, y1: 2.0 }, 1.5), null, '横线应无遮盖');
  eq(R.coveredPixelRange({ x0: 2.0, y0: 2.0, x1: 2.0, y1: 2.0 }, 1), null, '点应无遮盖');
  assert(!R.pixelIntersectsRect(2, 2, { x0: 2.0, y0: 2.0, x1: 2.0, y1: 2.0 }, 1), '点不与任何像素正面积相交');
});

test('子像素矩形只遮盖它落入的那一个像素', () => {
  const rect = { x0: 0.1, y0: 0.1, x1: 0.2, y1: 0.2 };
  const range = R.coveredPixelRange(rect, 1.25);
  eq(JSON.stringify(range), JSON.stringify({ x0: 0, y0: 0, x1: 0, y1: 0 }), '应只覆盖像素 (0,0)');
});

test('负坐标 / 部分越界矩形被裁剪，不崩溃、不越界写', () => {
  const img = R.makeTestImage(8, 8); // 1.25 倍下对应 CSS 6.4×6.4
  const rect = { x0: -5, y0: -5, x1: 1.0, y1: 1.0 };
  const out = R.applyRedaction(img, [rect], 1.25, FILL);
  const v = R.verifyRedaction(img, out, [rect], 1.25, FILL);
  eq(v.leakedCount, 0, '越界矩形漏遮');
  eq(v.corruptedCount, 0, '越界矩形误伤');
  // 像素 (0,0)、(1,0)、(0,1)、(1,1) 应被遮盖（CSS [0,1.0) 覆盖物理像素列 0、1）
  eq(out.data[0], FILL[0], '像素 (0,0) 应被遮盖');
  eq(out.data[(1 * 8 + 1) * 4], FILL[0], '像素 (1,1) 应被遮盖');
});

test('完全在图外的矩形不改动任何像素', () => {
  const img = R.makeTestImage(16, 16);
  const rect = { x0: 100, y0: 100, x1: 120, y1: 120 };
  const out = R.applyRedaction(img, [rect], 1.5, FILL);
  const v = R.verifyRedaction(img, out, [rect], 1.5, FILL);
  eq(v.leakedCount + v.corruptedCount, 0, '图外矩形不应产生任何像素变化');
  eq(out.paintedPixels, 0, '图外矩形不应有涂写计数');
});

test('相邻矩形共享边：并集无缝、无重叠误伤', () => {
  const img = R.makeTestImage(32, 16);
  const a = { x0: 0.8, y0: 0.8, x1: 1.6, y1: 1.6 };
  const b = { x0: 1.6, y0: 0.8, x1: 2.4, y1: 1.6 };
  const out = R.applyRedaction(img, [a, b], 1.25, FILL);
  const v = R.verifyRedaction(img, out, [a, b], 1.25, FILL);
  eq(v.leakedCount, 0, '相邻矩形之间出现漏遮缝隙');
  eq(v.corruptedCount, 0, '相邻矩形误伤');
  eq(out.data[(1 * 32 + 1) * 4], FILL[0], '像素列 1 应被遮盖');
  eq(out.data[(1 * 32 + 2) * 4], FILL[0], '像素列 2 应被遮盖');
  assert(out.data[(1 * 32 + 3) * 4] !== FILL[0], '像素列 3 不应被遮盖');
});

test('部分重叠的矩形：并集正确、重叠区不重复出错', () => {
  const img = R.makeTestImage(32, 32);
  const a = { x0: 0.4, y0: 0.4, x1: 2.0, y1: 2.0 };
  const b = { x0: 1.2, y0: 1.2, x1: 3.2, y1: 3.2 };
  const out = R.applyRedaction(img, [a, b], 1.25, FILL);
  const v = R.verifyRedaction(img, out, [a, b], 1.25, FILL);
  eq(v.leakedCount, 0, '重叠矩形漏遮');
  eq(v.corruptedCount, 0, '重叠矩形误伤');
});

test('applyRedaction 不修改输入图像', () => {
  const img = R.makeTestImage(16, 16);
  const snapshot = new Uint8ClampedArray(img.data);
  R.applyRedaction(img, [{ x0: 0, y0: 0, x1: 3, y1: 3 }], 1.25, FILL);
  eq(Buffer.from(img.data).equals(Buffer.from(snapshot)), true, '输入图像被原地修改');
});

test('不支持的倍率抛出异常', () => {
  let threw = false;
  try { R.coveredPixelRange({ x0: 0, y0: 0, x1: 1, y1: 1 }, 2); } catch (e) { threw = true; }
  assert(threw, '倍率 2 应抛出异常');
});

/* ---------- 3. 题面复现：1.25 倍、32 个标记、248 个漏遮像素 ---------- */

// 构造 32 个边落在像素中点的矩形：30 个覆盖 3×3 像素，2 个覆盖 2×2 像素。
// “只遮完全落入像素”的典型实现每个 3×3 矩形漏 8 像素、每个 2×2 矩形漏 4 像素，
// 合计 30×8 + 2×4 = 248。
function build248Case() {
  const px = 0.8; // 1.25 倍下每个物理像素的 CSS 边长
  const rects = [];
  for (let r = 0; r < 3; r++) {
    for (let c = 0; c < 10; c++) {
      const i0 = c * 5, j0 = r * 5;
      rects.push({ x0: i0 * px + 0.4, y0: j0 * px + 0.4, x1: (i0 + 2) * px + 0.4, y1: (j0 + 2) * px + 0.4 });
    }
  }
  rects.push({ x0: 0 * px + 0.4, y0: 20 * px + 0.4, x1: 1 * px + 0.4, y1: 21 * px + 0.4 });
  rects.push({ x0: 5 * px + 0.4, y0: 20 * px + 0.4, x1: 6 * px + 0.4, y1: 21 * px + 0.4 });
  return { rects: rects, cssW: 160, cssH: 120 };
}

test('复现题面：1.25 倍 32 个标记，典型取整实现逐像素仍漏 248 个', () => {
  const c = build248Case();
  eq(c.rects.length, 32, '用例应为 32 个标记');
  const img = R.makeTestImage(Math.round(c.cssW * 1.25), Math.round(c.cssH * 1.25)); // 200×150
  const naive = naiveFullyInside(img, c.rects, 1.25, FILL);
  const v = R.verifyRedaction(img, naive, c.rects, 1.25, FILL);
  eq(v.leakedCount, 248, '典型实现漏遮像素数应复现为 248');
  eq(v.corruptedCount, 0, '典型实现不应误伤');
});

test('本实现：同一用例 0 漏遮、0 误伤', () => {
  const c = build248Case();
  const img = R.makeTestImage(Math.round(c.cssW * 1.25), Math.round(c.cssH * 1.25));
  const out = R.applyRedaction(img, c.rects, 1.25, FILL);
  const v = R.verifyRedaction(img, out, c.rects, 1.25, FILL);
  eq(v.leakedCount, 0, '本实现漏遮');
  eq(v.corruptedCount, 0, '本实现误伤');
});

test('反例可检出：整外接矩形涂掉会被判为误伤', () => {
  const c = build248Case();
  const img = R.makeTestImage(Math.round(c.cssW * 1.25), Math.round(c.cssH * 1.25));
  const boxed = naiveBoundingBox(img, c.rects, 1.25, FILL);
  const v = R.verifyRedaction(img, boxed, c.rects, 1.25, FILL);
  eq(v.leakedCount, 0, '外接矩形方案不应漏遮');
  assert(v.corruptedCount > 0, '外接矩形方案应被检出误伤公开像素');
});

/* ---------- 4. 改变倍率与排列后继续逐像素核对 ---------- */
test('32 个相邻/部分重叠标记 × 倍率 {1, 1.25, 1.5} × 3 种排列：全部 0 漏遮 0 误伤', () => {
  const cssW = 160, cssH = 120;
  for (const scale of [1, 1.25, 1.5]) {
    for (const seed of [11, 222, 3333]) {
      const rects = R.makeClusteredRects(seed, 32, cssW, cssH);
      eq(rects.length, 32, '排列应含 32 个标记');
      const img = R.makeTestImage(Math.round(cssW * scale), Math.round(cssH * scale));
      const out = R.applyRedaction(img, rects, scale, FILL);
      const v = R.verifyRedaction(img, out, rects, scale, FILL);
      eq(v.leakedCount, 0, 'scale=' + scale + ' seed=' + seed + ' 漏遮 ' + JSON.stringify(v.leaked));
      eq(v.corruptedCount, 0, 'scale=' + scale + ' seed=' + seed + ' 误伤 ' + JSON.stringify(v.corrupted));
    }
  }
});

test('1.5 倍下边落在像素中点的矩形同样精确（边界扫描）', () => {
  const px = 2 / 3; // 1.5 倍下每个物理像素的 CSS 边长
  const img = R.makeTestImage(60, 60);
  const rects = [];
  for (let k = 0; k < 8; k++) {
    const i0 = k * 6, j0 = (k % 4) * 12;
    rects.push({ x0: i0 * px + px / 2, y0: j0 * px + px / 2, x1: (i0 + 3) * px + px / 2, y1: (j0 + 3) * px + px / 2 });
  }
  const out = R.applyRedaction(img, rects, 1.5, FILL);
  const v = R.verifyRedaction(img, out, rects, 1.5, FILL);
  eq(v.leakedCount, 0, '1.5 倍中点边界漏遮');
  eq(v.corruptedCount, 0, '1.5 倍中点边界误伤');
});

/* ---------- 5. 性能 ---------- */
test('性能：800×600 图 + 5000 个矩形，遮盖 + 抽查', () => {
  const img = R.makeTestImage(800, 600);
  const rnd = R.mulberry32(7);
  const rects = [];
  for (let k = 0; k < 5000; k++) {
    const x0 = rnd() * 620, y0 = rnd() * 460;
    rects.push({ x0: x0, y0: y0, x1: x0 + 1 + rnd() * 30, y1: y0 + 1 + rnd() * 30 });
  }
  const t0 = process.hrtime.bigint();
  const out = R.applyRedaction(img, rects, 1.25, FILL);
  const ms = Number(process.hrtime.bigint() - t0) / 1e6;
  console.log('          遮盖耗时 ' + ms.toFixed(1) + ' ms（5000 矩形，800×600）');
  assert(ms < 3000, '遮盖耗时超过 3000 ms 预算：' + ms.toFixed(1));
  // 随机抽查 2000 个像素，逐像素对照独立谓词
  const rnd2 = R.mulberry32(99);
  for (let k = 0; k < 2000; k++) {
    const x = Math.floor(rnd2() * 800), y = Math.floor(rnd2() * 600);
    let should = false;
    for (const rect of rects) {
      if (R.pixelIntersectsRect(x, y, rect, 1.25)) { should = true; break; }
    }
    const idx = (y * 800 + x) * 4;
    if (should) {
      eq(out.data[idx], FILL[0], '抽查像素 (' + x + ',' + y + ') 应遮未遮');
    } else {
      eq(out.data[idx], img.data[idx], '抽查像素 (' + x + ',' + y + ') 被误改');
      eq(out.data[idx + 1], img.data[idx + 1], '抽查像素 (' + x + ',' + y + ') 被误改');
    }
  }
});

/* ---------- 6. 数据最小化 / 无网络 ---------- */
test('数据最小化：应用源码不含网络、存储、外部资源引用', () => {
  const rootDir = path.join(__dirname, '..');
  const files = ['index.html', 'styles.css', 'src/app.js', 'src/redact-core.js', 'src/selftest.js'];
  const banned = [
    [/fetch\s*\(/, 'fetch 网络请求'],
    [/XMLHttpRequest/, 'XMLHttpRequest'],
    [/WebSocket/, 'WebSocket'],
    [/EventSource/, 'EventSource'],
    [/sendBeacon/, 'sendBeacon'],
    [/localStorage/, 'localStorage 持久化'],
    [/sessionStorage/, 'sessionStorage'],
    [/indexedDB/, 'indexedDB'],
    [/document\.cookie/, 'cookie'],
    [/https?:\/\//, '外部 URL'],
    [/url\s*\(/, 'CSS url() 资源引用'],
    [/<script[^>]+src=["'](?!src\/)/, '外部脚本'],
  ];
  for (const f of files) {
    const src = fs.readFileSync(path.join(rootDir, f), 'utf8');
    for (const pair of banned) {
      assert(!pair[0].test(src), f + ' 命中禁止项：' + pair[1]);
    }
  }
});

/* ---------- 汇总 ---------- */
console.log('');
console.log('通过 ' + passed + ' 项，失败 ' + failed + ' 项');
process.exit(failed === 0 ? 0 : 1);
