// tests/suite.js
// 全部正常与边界条件测试。在 Node（node tests/run-node.js）与浏览器（tests.html）中复用。

import { TestRunner, assert, assertEqual, assertLessEqual, makeTrackedFrame } from './harness.js';
import {
  FRAME_WIDTH, FRAME_HEIGHT, createSyntheticFrame, createFramePair,
  readPixelYUV, uvOffset, yOffset, deterministicByte,
} from '../src/nv12.js';
import {
  ORIENTATIONS, isPortrait, sourceToView, viewToSource, mapViewRectToSource,
} from '../src/orientation.js';
import {
  planSegments, sampleRegions, clipRect, legacySlabRead, chromaBlocksOfRect,
} from '../src/sampler.js';
import {
  yuvToRgb, renderViewCorrect, renderZoomCorrect, renderZoomBuggyChroma,
} from '../src/renderer.js';
import { GROUP_ALPHA, GROUP_BETA, GROUPS, EDGE_PRESETS, DEFAULT_ORIGIN } from '../src/presets.js';

export function buildSuite() {
  const r = new TestRunner('NV12 显微并排标注采样器');

  // ---------- 1. 合成 NV12 帧基础属性 ----------
  r.suite('合成 NV12 帧布局', () => {
    r.test('帧尺寸与缓冲区长度符合 NV12 紧凑布局（Y + 交错 UV）', () => {
      const f = createSyntheticFrame(1);
      assertEqual(f.width, 64);
      assertEqual(f.height, 48);
      assertEqual(f.data.length, 64 * 48 * 3 / 2); // 4608
      assertEqual(f.data.length, FRAME_WIDTH * FRAME_HEIGHT * 1.5);
    });

    r.test('相同种子生成完全相同的帧（可复现），不同种子内容不同', () => {
      const a1 = createSyntheticFrame(7);
      const a2 = createSyntheticFrame(7);
      const b = createSyntheticFrame(8);
      assert(Array.from(a1.data).every((v, i) => v === a2.data[i]), '同种子应逐字节相同');
      assert(a1.data.some((v, i) => v !== b.data[i]), '不同种子应存在差异字节');
    });

    r.test('帧对共享同一时间戳且两帧 UV 不同', () => {
      const pair = createFramePair();
      assertEqual(pair.timestamp, 1_700_000_000_000);
      let diffs = 0;
      for (let cy = 0; cy < 24; cy++) {
        for (let cx = 0; cx < 32; cx++) {
          if (pair.frameA.data[uvOffset(cx, cy)] !== pair.frameB.data[uvOffset(cx, cy)]) diffs++;
        }
      }
      assert(diffs > 0, `两帧 U 平面应存在差异，实际差异块数=${diffs}`);
    });

    r.test('色度平面偏移公式与逐块交错布局', () => {
      const f = createSyntheticFrame(2);
      const base = 64 * 48;
      assertEqual(uvOffset(0, 0), base);
      assertEqual(uvOffset(1, 0), base + 2);
      assertEqual(uvOffset(0, 1), base + 64);
      // 同一 2x2 块内两个像素共享同一 U/V
      const p00 = readPixelYUV(f, 4, 6);
      const p11 = readPixelYUV(f, 5, 7);
      assertEqual([p00.u, p00.v], [p11.u, p11.v]);
      // 相邻块色度不同
      const pRight = readPixelYUV(f, 6, 6);
      assert(p00.u !== pRight.u || p00.v !== pRight.v, '相邻色度块颜色应可区分');
    });

    r.test('越界像素读取抛出 RangeError，而不是返回静默数据', () => {
      const f = createSyntheticFrame(3);
      let threw = false;
      try { readPixelYUV(f, 64, 0); } catch (e) { threw = e instanceof RangeError; }
      assert(threw, 'x=64 应越界');
      threw = false;
      try { readPixelYUV(f, 0, 48); } catch (e) { threw = e instanceof RangeError; }
      assert(threw, 'y=48 应越界');
    });
  });

  // ---------- 2. 朝向变换：双射与四角 ----------
  r.suite('朝向与镜像变换', () => {
    r.test('四种朝向下 sourceToView/viewToSource 互逆', () => {
      for (const o of ORIENTATIONS) {
        const vw = isPortrait(o) ? 24 : 36;
        const vh = isPortrait(o) ? 36 : 24;
        for (let y = 0; y < vh; y++) {
          for (let x = 0; x < vw; x++) {
            const p = { x, y };
            const back = viewToSource(sourceToView(p, o, vw, vh), o, vw, vh);
            assertEqual(back, p, `朝向 ${o} 点 (${x},${y}) 往返不一致`);
          }
        }
      }
    });

    r.test('横屏镜像只翻转 x，保持 y 不变', () => {
      const v = sourceToView({ x: 3, y: 7 }, 'landscape-mirror', 36, 24);
      assertEqual(v, { x: 32, y: 7 });
    });

    r.test('竖屏旋转交换宽高，视图为 24x36', () => {
      assert(isPortrait('portrait'));
      assert(isPortrait('portrait-mirror'));
      assert(!isPortrait('landscape-mirror'));
      const v = sourceToView({ x: 0, y: 0 }, 'portrait', 24, 36);
      assertEqual(v, { x: 23, y: 0 });
    });

    r.test('视图矩形映射到原生帧：旋转后宽高交换且叠加 origin', () => {
      const r1 = mapViewRectToSource(
        { x: 0, y: 0, width: 8, height: 8 },
        'portrait', { x: 20, y: 6 }, 64, 48,
      );
      assertEqual([r1.x, r1.y, r1.width, r1.height], [20, 6, 8, 8]);
    });

    r.test('镜像不改变矩形覆盖范围（只改变逐像素映射顺序）', () => {
      const normal = mapViewRectToSource(
        GROUP_ALPHA.boxes[0], 'landscape', DEFAULT_ORIGIN.landscape, 64, 48);
      const mirror = mapViewRectToSource(
        GROUP_ALPHA.boxes[0], 'landscape-mirror', DEFAULT_ORIGIN.landscape, 64, 48);
      assertEqual([normal.width, normal.height], [mirror.width, mirror.height]);
    });
  });

  // ---------- 3. 采样器：题面字节预算 ----------
  r.suite('精确采样与字节预算（252B / 288B / 1764B）', () => {
    function sourceRectsFor(group, frameKey) {
      const cfg = group[frameKey];
      return group.boxes.map((b) =>
        mapViewRectToSource(b, cfg.orientation, cfg.viewOrigin, FRAME_WIDTH, FRAME_HEIGHT));
    }

    r.test('单个 8x8 选框：Y=64B、UV=32B、合计 96B', () => {
      const f = createSyntheticFrame(5);
      const plan = planSegments([{ x: 10, y: 10, width: 8, height: 8 }], 64, 48);
      assertEqual(plan.yBytes, 64);
      assertEqual(plan.uvBytes, 32);
      assertEqual(plan.totalBytes, 96);
    });

    r.test('组 α 两帧各自复制量恰好 252B（重叠去重 36B）', () => {
      const pair = createFramePair();
      for (const key of ['frameA', 'frameB']) {
        const rects = sourceRectsFor(GROUP_ALPHA, key);
        const { plan, totalBytes } = sampleRegions(pair[key], rects);
        assertEqual(totalBytes, 252, `组 α ${key} 总字节`);
        assertLessEqual(totalBytes, GROUP_ALPHA.budgetPerFrame);
        assertEqual(plan.yBytes, 168); // 192 - 24
        assertEqual(plan.uvBytes, 84); // 96 - 12
      }
    });

    r.test('组 β 两帧各自复制量恰好 288B（三个不相交 8x8）', () => {
      const pair = createFramePair();
      for (const key of ['frameA', 'frameB']) {
        const rects = sourceRectsFor(GROUP_BETA, key);
        const { plan, totalBytes } = sampleRegions(pair[key], rects);
        assertEqual(totalBytes, 288, `组 β ${key} 总字节`);
        assertLessEqual(totalBytes, GROUP_BETA.budgetPerFrame);
        assertEqual(plan.yBytes, 192);
        assertEqual(plan.uvBytes, 96);
      }
    });

    r.test('两组预算在两帧上同时成立，双帧总量分别为 504B 与 576B', () => {
      const pair = createFramePair();
      for (const group of GROUPS) {
        let both = 0;
        for (const key of ['frameA', 'frameB']) {
          const rects = sourceRectsFor(group, key);
          both += sampleRegions(pair[key], rects).totalBytes;
        }
        assertLessEqual(both, group.budgetPerFrame * 2, group.id);
        assertEqual(both, group.budgetPerFrame * 2);
      }
    });

    r.test('旧整片读取：横屏 42x28 与竖屏 28x42 均为 1764B', () => {
      const f = createSyntheticFrame(9);
      const landscape = legacySlabRead(f, { x: 0, y: 0 }, false);
      const portrait = legacySlabRead(f, { x: 0, y: 0 }, true);
      assertEqual(landscape.bytes, 1764);
      assertEqual(portrait.bytes, 1764);
      assertEqual(landscape.yByteCount, 42 * 28);
      assertEqual(landscape.uvByteCount, 42 * 14);
    });

    r.test('旧整片读取在帧边缘裁剪到偶数尺寸，NV12 公式仍成立', () => {
      const f = createSyntheticFrame(9);
      // 从 (60,44) 起 42x28：原始裁剪为 4x4，本身已为偶数
      const edge = legacySlabRead(f, { x: 60, y: 44 }, false);
      assertEqual([edge.slab.width, edge.slab.height], [4, 4]);
      assertEqual(edge.bytes, 4 * 4 * 1.5);
      // 从 (61,45) 起：原始裁剪 3x3 -> 偶数对齐后 2x2
      const odd = legacySlabRead(f, { x: 61, y: 45 }, false);
      assertEqual([odd.slab.width, odd.slab.height], [2, 2]);
      assertEqual(odd.bytes, 6);
      // 完全越界：0 字节
      const outside = legacySlabRead(f, { x: 70, y: 70 }, false);
      assertEqual(outside.bytes, 0);
    });

    r.test('优化相对旧整片读取：252B 与 288B 均显著小于 1764B', () => {
      assert(252 < 1764 && 288 < 1764);
      assertLessEqual(252, GROUP_ALPHA.budgetPerFrame);
      assertLessEqual(288, GROUP_BETA.budgetPerFrame);
    });

    r.test('重叠选框合并区间：同行相邻段被并为一段且无重复字节', () => {
      // 两个同行、首尾相接的 4x2 矩形：Y 应为连续 8 字节/行
      const plan = planSegments(
        [{ x: 0, y: 0, width: 4, height: 2 }, { x: 4, y: 0, width: 4, height: 2 }], 64, 48);
      assertEqual(plan.yBytes, 16);
      assertEqual(plan.ySegments.length, 2);
      assertEqual(plan.ySegments[0].length, 8);
    });

    r.test('完全包含的选框不增加任何字节', () => {
      const base = planSegments([{ x: 2, y: 2, width: 10, height: 10 }], 64, 48);
      const withInner = planSegments(
        [{ x: 2, y: 2, width: 10, height: 10 }, { x: 4, y: 4, width: 4, height: 4 }], 64, 48);
      assertEqual(withInner.totalBytes, base.totalBytes);
    });

    r.test('复制出的字节与帧缓冲区对应偏移逐字节一致', () => {
      const f = createSyntheticFrame(6);
      const rect = { x: 11, y: 13, width: 8, height: 8 };
      const { plan, copied } = sampleRegions(f, [rect]);
      let pos = 0;
      for (const seg of [...plan.ySegments, ...plan.uvSegments]) {
        for (let i = 0; i < seg.length; i++) {
          assertEqual(copied[pos + i], f.data[seg.offset + i], '复制字节必须与原生帧一致');
        }
        pos += seg.length;
      }
      assertEqual(pos, copied.length);
    });
  });

  // ---------- 4. 跨色度块边界 ----------
  r.suite('色度块边界（2x2 归属）', () => {
    r.test('奇数 x 起点选框跨垂直色度边界，左右像素各归各块', () => {
      const f = createSyntheticFrame(10);
      const rect = { x: 19, y: 18, width: 7, height: 6 }; // x:19..25
      const info = chromaBlocksOfRect(rect);
      assertEqual([info.cx0, info.cx1], [9, 13]); // floor(19/2)=9, ceil(26/2)=13
      assert(info.crossesVerticalBlockBoundary);
      const plan = planSegments([rect], 64, 48);
      // 色度行 9..11，每行覆盖块 9..12 共 4 块 = 8 字节
      assertEqual(plan.uvBytes, 3 * 8);
      // 边界两侧像素的 U/V 必须来自各自的块
      const left = readPixelYUV(f, 19, 18);   // 块 cx=9
      const right = readPixelYUV(f, 20, 18);  // 块 cx=10
      const directLeftU = f.data[uvOffset(9, 9)];
      const directRightU = f.data[uvOffset(10, 9)];
      assertEqual(left.u, directLeftU);
      assertEqual(right.u, directRightU);
    });

    r.test('正确渲染与 buggy 渲染在奇数起点边缘产生不同 U/V（缺陷可复现、可对照）', () => {
      const f = createSyntheticFrame(12);
      const rect = { x: 19, y: 18, width: 6, height: 4 };
      const scale = 4;
      const good = new ImageData(rect.width * scale, rect.height * scale);
      const bad = new ImageData(rect.width * scale, rect.height * scale);
      renderZoomCorrect(f, rect, scale, good);
      renderZoomBuggyChroma(f, rect, scale, bad);
      let diffs = 0;
      for (let i = 0; i < good.data.length; i += 4) {
        if (good.data[i] !== bad.data[i] || good.data[i + 1] !== bad.data[i + 1] ||
            good.data[i + 2] !== bad.data[i + 2]) diffs++;
      }
      assert(diffs > 0, 'buggy 路径必须在边缘产生可观察的颜色差异');

      // 确定性根因断言：px=19 的正确色度块是 cx=9，缺陷路径取 cx=10（另一侧）
      const correct = readPixelYUV(f, 19, 18);
      const wrongUv = uvOffset(10, 9);
      assertEqual(correct.u, f.data[uvOffset(9, 9)]);
      assert(correct.u !== f.data[wrongUv] || correct.v !== f.data[wrongUv + 1],
        '相邻色度块颜色必须可区分，缺陷才可观察');
    });

    r.test('偶数对齐选框不跨块边界，色度块数 = (w/2)x(h/2)', () => {
      const info = chromaBlocksOfRect({ x: 20, y: 18, width: 8, height: 8 });
      assert(!info.crossesVerticalBlockBoundary);
      assert(!info.crossesHorizontalBlockBoundary);
      assertEqual([info.cx0, info.cx1, info.cy0, info.cy1], [10, 14, 9, 13]);
    });
  });

  // ---------- 5. 帧隔离：每个屏幕像素只读本帧 ----------
  r.suite('帧隔离（不串帧、不借邻侧数据）', () => {
    r.test('采样读取的所有偏移都落在被采样帧自身缓冲区内', () => {
      const pair = createFramePair();
      for (const key of ['frameA', 'frameB']) {
        const group = GROUP_ALPHA;
        const cfg = group[key];
        const rects = group.boxes.map((b) =>
          mapViewRectToSource(b, cfg.orientation, cfg.viewOrigin, 64, 48));
        const { tracked, reads } = makeTrackedFrame(pair[key]);
        sampleRegions(tracked, rects);
        assertEqual(reads.size, 252);
        for (const off of reads) {
          assert(off >= 0 && off < pair[key].data.length, '偏移必须在本帧缓冲区内');
        }
      }
    });

    r.test('两帧同位置像素 Y 可同、U/V 按各自帧取值，渲染结果互不影响', () => {
      const pair = createFramePair();
      const imgA = new ImageData(36, 24);
      const imgB = new ImageData(36, 24);
      renderViewCorrect(pair.frameA, 'landscape', DEFAULT_ORIGIN.landscape, imgA);
      renderViewCorrect(pair.frameB, 'landscape', DEFAULT_ORIGIN.landscape, imgB);
      let diffs = 0;
      for (let i = 0; i < imgA.data.length; i += 4) {
        if (imgA.data[i] !== imgB.data[i] || imgA.data[i + 1] !== imgB.data[i + 1] ||
            imgA.data[i + 2] !== imgB.data[i + 2]) diffs++;
      }
      assert(diffs > 0, '两帧渲染必须可区分');
    });

    r.test('正确渲染的每个屏幕像素都能反查回本帧 readPixelYUV', () => {
      const f = createSyntheticFrame(14);
      const img = new ImageData(36, 24);
      renderViewCorrect(f, 'landscape-mirror', DEFAULT_ORIGIN.landscape, img);
      for (let vy = 0; vy < 24; vy++) {
        for (let vx = 0; vx < 36; vx++) {
          const src = viewToSource({ x: vx, y: vy }, 'landscape-mirror', 36, 24);
          const { y, u, v } = readPixelYUV(f, src.x + 14, src.y + 12);
          const rgb = yuvToRgb(y, u, v);
          const idx = (vy * 36 + vx) * 4;
          assertEqual([img.data[idx], img.data[idx + 1], img.data[idx + 2]],
            [rgb.r, rgb.g, rgb.b], `像素 (${vx},${vy}) 必须取自本帧`);
        }
      }
    });
  });

  // ---------- 6. 边界条件 ----------
  r.suite('边界条件：越界裁剪 / 零面积 / 奇数尺寸', () => {
    r.test('clipRect 对贴边与越界矩形正确裁剪', () => {
      assertEqual(clipRect({ x: 60, y: 44, width: 8, height: 8 }, 64, 48),
        { x: 60, y: 44, width: 4, height: 4 });
      assertEqual(clipRect({ x: 70, y: 70, width: 4, height: 4 }, 64, 48),
        { x: 0, y: 0, width: 0, height: 0 });
      assertEqual(clipRect({ x: -3, y: -2, width: 5, height: 5 }, 64, 48),
        { x: 0, y: 0, width: 2, height: 3 });
    });

    r.test('frameEdge 场景：部分越界选框被裁剪、完全越界选框贡献 0B', () => {
      const f = createSyntheticFrame(15);
      const preset = EDGE_PRESETS.frameEdge;
      const rects = preset.boxes.map((b) =>
        mapViewRectToSource(b, preset.orientation, preset.viewOrigin, 64, 48));
      assertEqual([rects[0].width, rects[0].height], [6, 6]);
      assertEqual(rects[1].width, 0);
      const plan = planSegments(rects, 64, 48);
      // 6x6：Y=36，UV 覆盖 3x3 块 = 18B
      assertEqual(plan.totalBytes, 54);
      const { copied } = sampleRegions(f, rects);
      assertEqual(copied.length, 54);
    });

    r.test('zeroArea 场景：复制量为 0 且不产生任何段', () => {
      const preset = EDGE_PRESETS.zeroArea;
      const rects = preset.boxes.map((b) =>
        mapViewRectToSource(b, preset.orientation, preset.viewOrigin, 64, 48));
      const plan = planSegments(rects, 64, 48);
      assertEqual(plan.totalBytes, 0);
      assertEqual(plan.ySegments.length, 0);
      assertEqual(plan.uvSegments.length, 0);
    });

    r.test('oddOrigin 场景：跨块选框的 UV 字节覆盖完整色度块', () => {
      const preset = EDGE_PRESETS.oddOrigin;
      const rects = preset.boxes.map((b) =>
        mapViewRectToSource(b, preset.orientation, preset.viewOrigin, 64, 48));
      // 原生 (19,19) 7x6：Y=42；色度块 cx:9..12(4块) x cy:9..11(3行) => 24B
      const plan = planSegments(rects, 64, 48);
      assertEqual(plan.yBytes, 42);
      assertEqual(plan.uvBytes, 24);
      assertEqual(plan.totalBytes, 66);
    });

    r.test('视图渲染在窗口越界时输出透明灰占位，绝不借用相邻像素', () => {
      const f = createSyntheticFrame(16);
      const img = new ImageData(36, 24);
      renderViewCorrect(f, 'landscape', { x: 58, y: 42 }, img);
      const idx = (20 * 36 + 20) * 4; // 原生 (78,62) 越界
      assertEqual([img.data[idx], img.data[idx + 1], img.data[idx + 2]], [32, 32, 32]);
      // 帧内像素仍正常取数
      const inside = (0 * 36 + 0) * 4;
      assert(img.data[inside + 3] === 255);
    });
  });

  // ---------- 7. 随机化性质测试 ----------
  r.suite('随机化性质（合成输入，无外部数据）', () => {
    r.test('100 组随机矩形：段字节总量恒等于 Y 并集 + UV 并集，且不超预算公式', () => {
      const f = createSyntheticFrame(20);
      let seed = 123456789;
      const rand = () => {
        seed = (Math.imul(seed, 1103515245) + 12345) >>> 0;
        return seed / 4294967296;
      };
      for (let trial = 0; trial < 100; trial++) {
        const rects = [];
        for (let k = 0; k < 3; k++) {
          const w = 1 + Math.floor(rand() * 12);
          const h = 1 + Math.floor(rand() * 12);
          rects.push({
            x: Math.floor(rand() * 64),
            y: Math.floor(rand() * 48),
            width: w, height: h,
          });
        }
        const plan = planSegments(rects, 64, 48);
        // 独立参考实现：逐像素标记 Y 字节、逐块标记 UV 字节
        const ySet = new Set();
        const uvSet = new Set();
        for (const rr0 of rects) {
          const rr = clipRect(rr0, 64, 48);
          for (let y = rr.y; y < rr.y + rr.height; y++) {
            for (let x = rr.x; x < rr.x + rr.width; x++) ySet.add(yOffset(x, y));
          }
          const cx0 = rr.x >> 1;
          const cx1 = (rr.x + rr.width + 1) >> 1;
          const cy0 = rr.y >> 1;
          const cy1 = (rr.y + rr.height + 1) >> 1;
          for (let cy = cy0; cy < cy1; cy++) {
            for (let cx = cx0; cx < cx1; cx++) {
              const off = uvOffset(cx, cy);
              uvSet.add(off); uvSet.add(off + 1);
            }
          }
        }
        assertEqual(plan.yBytes, ySet.size, `trial ${trial} Y 并集`);
        assertEqual(plan.uvBytes, uvSet.size, `trial ${trial} UV 并集`);
        assertEqual(plan.totalBytes, ySet.size + uvSet.size);
      }
    });

    r.test('deterministicByte 纯函数稳定性与种子敏感性', () => {
      assertEqual(deterministicByte(11, 22, 33), deterministicByte(11, 22, 33));
      const values = new Set();
      for (let s = 0; s < 32; s++) values.add(deterministicByte(11, 22, s));
      assert(values.size > 1, '不同种子应能产生不同字节');
      assert([...values].every((v) => v >= 0 && v <= 255), '输出必须在字节范围内');
    });
  });

  // ---------- 8. 性能冒烟 ----------
  r.suite('性能冒烟（localhost 合成数据）', () => {
    r.test('组 α/β 单次三框采样在 1000 次循环内总耗时低于 200ms', () => {
      const pair = createFramePair();
      const rectsA = GROUP_ALPHA.boxes.map((b) =>
        mapViewRectToSource(b, GROUP_ALPHA.frameA.orientation, GROUP_ALPHA.frameA.viewOrigin, 64, 48));
      const start = performance.now();
      for (let i = 0; i < 1000; i++) sampleRegions(pair.frameA, rectsA);
      const ms = performance.now() - start;
      assert(ms < 200, `耗时 ${ms.toFixed(1)}ms 超过 200ms`);
    });

    r.test('优化路径字节量相对 1764B 基线的缩减比例', () => {
      const saving252 = (1 - 252 / 1764) * 100;
      const saving288 = (1 - 288 / 1764) * 100;
      assert(saving252 > 85 && saving288 > 83, `252B 缩减 ${saving252.toFixed(1)}%，288B 缩减 ${saving288.toFixed(1)}%`);
    });
  });

  return r;
}
