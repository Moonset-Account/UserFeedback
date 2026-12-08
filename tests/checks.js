// tests/checks.js
// 与运行环境无关的核验套件：Node 测试运行器与浏览器自检页/主应用共同导入。
// 所有断言基于 128×128 全画布逐像素比对；参考渲染器是这里独立写的
// 最直白实现（直接双层循环覆盖），与 src/core.js 的光栅化代码互为交叉验证。
// 本文件不得导入任何 Node 内置模块，以便浏览器直接加载。
// （package.json 声明 "type": "module"，Node 下 .js 同样按 ESM 解析。）

import {
  CANVAS_WIDTH,
  CANVAS_HEIGHT,
  ARCHIVE_LIMIT_BYTES,
  ARCHIVE_HEADER_BYTES,
  ARCHIVE_RECORD_BYTES,
  SignoffHistory,
  createBaseLayer,
  createBuffer,
  renderStamps,
  paintRect,
  diffBuffers,
  buffersEqual,
  countDarkPixels,
  encodeArchive,
  decodeArchive,
  ArchiveFormatError,
  naiveSnapshotArchiveBytes,
  makeThirtyTwoStamps,
  makeFortyFiveOverlapStamps,
  makeNormalSampleStamps,
  rectFromHex,
  overlapStats,
  benchmark,
  BRANCH_STAMP,
  LAST_STAMP_32,
} from '../src/core.js';

// ---------------------------------------------------------------------------
// 极简断言（不依赖 node:assert，浏览器/Node 通用）
// ---------------------------------------------------------------------------

function ok(cond, message) {
  if (!cond) throw new Error(message || '断言失败');
}
function eq(actual, expected, message) {
  if (actual !== expected) {
    throw new Error(`${message || '相等断言失败'}：期望 ${String(expected)}，实际 ${String(actual)}`);
  }
}
function deepEqBytes(actual, expected, message) {
  if (actual.length !== expected.length) throw new Error(`${message || '字节相等'}：长度 ${actual.length} ≠ ${expected.length}`);
  for (let i = 0; i < actual.length; i += 1) {
    if (actual[i] !== expected[i]) {
      throw new Error(`${message || '字节相等'}：第 ${i} 字节 ${actual[i]} ≠ ${expected[i]}`);
    }
  }
}

/**
 * 独立参考渲染器：不调用 core.renderStamps / paintRect，
 * 用最朴素的方式把每笔矩形逐像素直接覆盖到基准副本上（题面色块全部不透明）。
 */
export function referenceRenderOpaque(baseData, stamps, width = CANVAS_WIDTH, height = CANVAS_HEIGHT) {
  const out = new Uint8ClampedArray(baseData);
  for (const s of stamps) {
    const rx = s.x | 0;
    const ry = s.y | 0;
    const rw = s.w | 0;
    const rh = s.h | 0;
    const xBegin = rx > 0 ? rx : 0;
    const yBegin = ry > 0 ? ry : 0;
    const xEnd = rx + rw < width ? rx + rw : width;
    const yEnd = ry + rh < height ? ry + rh : height;
    for (let py = yBegin; py < yEnd; py += 1) {
      for (let px = xBegin; px < xEnd; px += 1) {
        const k = py * width * 4 + px * 4;
        out[k] = s.r;
        out[k + 1] = s.g;
        out[k + 2] = s.b;
        out[k + 3] = 255;
      }
    }
  }
  return out;
}

function pixelAt(buf, x, y, width = CANVAS_WIDTH) {
  const i = (y * width + x) * 4;
  return [buf[i], buf[i + 1], buf[i + 2], buf[i + 3]];
}

function findDarkAnchor(baseData, rect) {
  // 在指定矩形范围内找一个底层墨色像素，作为“原有笔迹”的锚点
  for (let y = rect.y; y < rect.y + rect.h; y += 1) {
    for (let x = rect.x; x < rect.x + rect.w; x += 1) {
      const [r, g, b, a] = pixelAt(baseData, x, y);
      if (a === 255 && 0.299 * r + 0.587 * g + 0.114 * b < 110) return { x, y };
    }
  }
  return null;
}

// ---------------------------------------------------------------------------
// 检查清单
// ---------------------------------------------------------------------------

export const CHECKS = [
  {
    category: '常规样例',
    name: '小画布手工矩形：坐标像素与独立参考实现完全一致',
    run() {
      const W = 16;
      const H = 12;
      const white = createBuffer(W, H, [255, 255, 255, 255]);
      const stamps = [
        rectFromHex(2, 2, 4, 3, '#FF0000'), // 红块 x2..5 y2..4
        rectFromHex(4, 3, 3, 2, '#00FF00'), // 绿块覆盖重叠区 x4..6 y3..4
      ];
      const got = renderStamps({ data: white }, stamps, W, H);
      const ref = referenceRenderOpaque(white, stamps, W, H);
      deepEqBytes(got, ref, 'core 渲染与独立参考不一致');
      eq(JSON.stringify(pixelAt(got, 3, 3, W)), '[255,0,0,255]', '红块内未被覆盖像素');
      eq(JSON.stringify(pixelAt(got, 5, 3, W)), '[0,255,0,255]', '重叠区应显示后一笔绿色');
      eq(JSON.stringify(pixelAt(got, 1, 1, W)), '[255,255,255,255]', '矩形外应为白纸');
      eq(JSON.stringify(pixelAt(got, 6, 5, W)), '[255,255,255,255]', '矩形外应为白纸');
      return '2 笔 × 16×12 逐像素一致，重叠覆盖顺序正确';
    },
  },
  {
    category: '常规样例',
    name: '常规 4 笔阶梯样例：撤销末笔后画面等于前三笔重放',
    run() {
      const base = createBaseLayer();
      const sample = makeNormalSampleStamps();
      const doc = new SignoffHistory(CANVAS_WIDTH, CANVAS_HEIGHT, base);
      for (const s of sample) doc.addStamp(s);
      const full = doc.render();
      const undone = doc.undo();
      ok(undone && undone.x === 44 && undone.y === 32, '撤销返回的应为第 4 笔');
      const afterUndo = doc.render();
      const expected = referenceRenderOpaque(base.data, sample.slice(0, 3));
      const d = diffBuffers(afterUndo, expected);
      eq(d.mismatchedPixels, 0, `撤销后与前三笔参考画面有 ${d.mismatchedPixels} 个失配像素`);
      const changed = diffBuffers(full, afterUndo);
      // 末笔是不透明矩形，它相对前三笔恰好改变整个矩形区域
      eq(changed.mismatchedPixels, sample[3].w * sample[3].h, '末笔覆盖像素数应等于其矩形面积');
      return `撤销后 16384 像素全部对上；末笔影响区 ${sample[3].w * sample[3].h} px`;
    },
  },
  {
    category: '题面主流程·32笔',
    name: '32 笔连续叠画：全画布逐像素等于独立参考重放',
    run() {
      const base = createBaseLayer();
      const stamps = makeThirtyTwoStamps();
      eq(stamps.length, 32, '场景必须是 32 笔');
      const doc = new SignoffHistory(CANVAS_WIDTH, CANVAS_HEIGHT, base);
      doc.loadStamps(stamps);
      const got = doc.render();
      const ref = referenceRenderOpaque(base.data, stamps);
      const d = diffBuffers(got, ref);
      eq(d.mismatchedPixels, 0, `32 笔渲染有 ${d.mismatchedPixels} 个像素与参考不符`);
      // 第 32 笔内部每一个像素都必须是其不透明颜色
      const last = stamps[31];
      eq(last.r, LAST_STAMP_32.r, '末笔颜色 R');
      for (let y = last.y; y < last.y + last.h; y += 1) {
        for (let x = last.x; x < last.x + last.w; x += 1) {
          const p = pixelAt(got, x, y);
          eq(p[0], last.r, `末笔内像素(${x},${y}) R`);
          eq(p[1], last.g, `末笔内像素(${x},${y}) G`);
          eq(p[2], last.b, `末笔内像素(${x},${y}) B`);
          eq(p[3], 255, `末笔内像素(${x},${y}) A`);
        }
      }
      return '32/32 笔、16384 像素与参考一致；末笔 1248 个像素均为不透明色块';
    },
  },
  {
    category: '题面主流程·撤销',
    name: '撤销第 32 笔：末笔区域露出下方原有笔迹，且与前 31 笔重放逐像素一致',
    run() {
      const base = createBaseLayer();
      const stamps = makeThirtyTwoStamps();
      const doc = new SignoffHistory(CANVAS_WIDTH, CANVAS_HEIGHT, base);
      doc.loadStamps(stamps);
      const state32 = doc.render();
      const popped = doc.undo();
      ok(popped, 'undo 应返回被撤销命令');
      eq(popped.id, 32, '被撤销的必须是第 32 笔');
      eq(doc.stamps.length, 31, '撤销后栈内剩 31 笔');
      eq(doc.redoStack.length, 1, 'redo 栈应有 1 笔');

      const state31 = doc.render();
      const expected31 = referenceRenderOpaque(base.data, stamps.slice(0, 31));
      const d = diffBuffers(state31, expected31);
      eq(d.mismatchedPixels, 0, `撤销后画面与前 31 笔参考有 ${d.mismatchedPixels} 失配`);

      const change = diffBuffers(state32, state31);
      eq(change.mismatchedPixels, LAST_STAMP_32.w * LAST_STAMP_32.h, '撤销前后差异必须恰好是末笔矩形面积');

      // 末笔矩形范围内必须能找到底层墨色笔迹锚点，且撤销后该锚点恢复为底层像素
      const anchor = findDarkAnchor(base.data, LAST_STAMP_32);
      ok(anchor, '末笔矩形范围内应存在被盖住的原有笔迹');
      const basePixel = pixelAt(base.data, anchor.x, anchor.y);
      const restoredPixel = pixelAt(state31, anchor.x, anchor.y);
      deepEqBytes(new Uint8ClampedArray(restoredPixel), new Uint8ClampedArray(basePixel), `笔迹锚点(${anchor.x},${anchor.y})应恢复`);
      const darkAfter = countDarkPixels(state31, CANVAS_WIDTH, CANVAS_HEIGHT);
      ok(darkAfter > 50, `撤销后全图深色笔迹像素应充足，实际 ${darkAfter}`);

      // 底层合成笔迹确定性：再次生成必须逐字节相同
      const base2 = createBaseLayer();
      ok(buffersEqual(base.data, base2.data), '底层笔迹必须确定性可复现');
      return `差异像素=${change.mismatchedPixels}（=末笔面积 ${LAST_STAMP_32.w * LAST_STAMP_32.h}）；笔迹锚点(${anchor.x},${anchor.y})恢复；全图深色像素 ${darkAfter}`;
    },
  },
  {
    category: '题面主流程·分支',
    name: '撤销后再做一笔：redo 分支被截断，旧第 32 笔不得重现',
    run() {
      const base = createBaseLayer();
      const stamps = makeThirtyTwoStamps();
      const doc = new SignoffHistory(CANVAS_WIDTH, CANVAS_HEIGHT, base);
      doc.loadStamps(stamps);
      doc.undo(); // 撤掉第 32 笔
      const state31 = doc.render();

      const added = doc.addStamp(BRANCH_STAMP); // 随后再做一笔
      eq(added.id, 32, '新笔在当前序列中编号为 32');
      eq(doc.stamps.length, 32, '当前历史为 31 旧笔 + 1 新笔');
      eq(doc.redoStack.length, 0, '新落印必须清空 redo 栈（旧分支截断）');
      eq(doc.canRedo, false, 'canRedo 必须为 false');
      eq(doc.redo(), null, 'redo 必须为空操作，旧第 32 笔不可找回');
      eq(doc.stamps.length, 32, '空 redo 不应改变历史长度');

      const branchState = doc.render();
      const expectedBranch = referenceRenderOpaque(base.data, [...stamps.slice(0, 31), BRANCH_STAMP]);
      const d = diffBuffers(branchState, expectedBranch);
      eq(d.mismatchedPixels, 0, `新分支画面与期望参考有 ${d.mismatchedPixels} 失配`);

      // 旧末笔中心 (64,63) 位于其矩形 (40,50,48,26) 内、且不在新笔矩形 (10,98,52,14) 内：
      // 此处必须保持“撤销后”的前 31 笔状态，而不是旧第 32 笔的红色。
      const oldCenter = pixelAt(branchState, 64, 63);
      const before = pixelAt(state31, 64, 63);
      deepEqBytes(new Uint8ClampedArray(oldCenter), new Uint8ClampedArray(before), '旧末笔中心不得被旧分支重新盖回');
      ok(!(oldCenter[0] === LAST_STAMP_32.r && oldCenter[1] === LAST_STAMP_32.g && oldCenter[2] === LAST_STAMP_32.b),
        '旧第 32 笔色块颜色不得在其中心重现');

      // 新笔自身区域必须是新颜色
      const np = pixelAt(branchState, BRANCH_STAMP.x + 10, BRANCH_STAMP.y + 7);
      eq(np[0], BRANCH_STAMP.r, '新笔 R');
      eq(np[1], BRANCH_STAMP.g, '新笔 G');
      eq(np[2], BRANCH_STAMP.b, '新笔 B');

      // 分支后的 32 条命令存档仍须满足上限且可往返
      const archive = doc.toArchive();
      ok(archive.byteLength <= ARCHIVE_LIMIT_BYTES, `分支后存档 ${archive.byteLength} B 超过 24KiB`);
      const decoded = decodeArchive(archive);
      eq(decoded.stamps.length, 32, '存档命令数');
      return `旧分支已截断；画面=前31笔+新笔逐像素一致；存档 ${archive.byteLength} B`;
    },
  },
  {
    category: '撤销语义',
    name: '通用 undo/redo 与“撤销后新画截断分支”语义',
    run() {
      const base = createBuffer(8, 8, [255, 255, 255, 255]);
      const doc = new SignoffHistory(8, 8, { width: 8, height: 8, data: base });
      const a = doc.addStamp(rectFromHex(0, 0, 2, 2, '#FF0000'));
      const b = doc.addStamp(rectFromHex(2, 2, 2, 2, '#00FF00'));
      ok(a && b, '两笔落印成功');
      eq(doc.undo().id, b.id, 'undo 撤 B');
      eq(doc.stamps.length, 1);
      eq(doc.redo().id, b.id, 'redo 取回 B');
      eq(doc.stamps.length, 2);
      doc.undo(); doc.undo();
      eq(doc.stamps.length, 0, '全部撤销');
      eq(pixelAt(doc.render(), 0, 0, 8)[0], 255, '全撤后回到白纸');
      const c = doc.addStamp(rectFromHex(4, 4, 2, 2, '#0000FF'));
      eq(doc.redoStack.length, 0, '在全撤状态下新画也清空 redo');
      eq(doc.redo(), null, '旧 A/B 分支不可 redo');
      const got = doc.render();
      const ref = referenceRenderOpaque(base, [c], 8, 8);
      eq(diffBuffers(got, ref, 8, 8).mismatchedPixels, 0, '新分支画面正确');
      return 'undo/redo 顺序、全撤回底、新画截断均正确';
    },
  },
  {
    category: '存档体积·32笔',
    name: '32 笔撤销历史独立存档 ≤ 24 KiB，且编解码往返一致',
    run() {
      const stamps = makeThirtyTwoStamps();
      const archive = encodeArchive({ width: CANVAS_WIDTH, height: CANVAS_HEIGHT, stamps });
      const limit = ARCHIVE_LIMIT_BYTES;
      ok(archive.byteLength <= limit, `存档 ${archive.byteLength} B > 上限 ${limit} B`);
      eq(archive.byteLength, ARCHIVE_HEADER_BYTES + 32 * ARCHIVE_RECORD_BYTES, '二进制长度应为头+记录');
      const decoded = decodeArchive(archive);
      eq(decoded.width, 128);
      eq(decoded.height, 128);
      eq(decoded.stamps.length, 32);
      for (let i = 0; i < 32; i += 1) {
        const a = stamps[i];
        const b = decoded.stamps[i];
        for (const k of ['x', 'y', 'w', 'h', 'r', 'g', 'b', 'a']) {
          eq(b[k], a[k], `往返后第 ${i + 1} 笔字段 ${k}`);
        }
      }
      // 用解码出的存档重建历史并渲染，必须与原场景逐像素一致（存档独立可复原）
      const base = createBaseLayer();
      const restored = renderStamps(base.data, decoded.stamps);
      const original = renderStamps(base.data, stamps);
      eq(diffBuffers(restored, original).mismatchedPixels, 0, '存档复原画面必须逐像素一致');

      const naive = naiveSnapshotArchiveBytes(32);
      eq(naive, 32 * 128 * 128 * 4, '旧全帧方案体积 = 2 MiB');
      eq(naive, 2 * 1024 * 1024, '旧方案确为 2,097,152 字节');
      ok(naive > limit * 800, `命令存档相对全帧快照应有数量级压缩（${naive}/${archive.byteLength}）`);
      return `RSG1 存档 ${archive.byteLength} B（上限 ${limit} B，占用 ${(100 * archive.byteLength / limit).toFixed(2)}%）；旧全帧方案 ${naive} B = 2.00 MiB，压缩比 ${(naive / archive.byteLength).toFixed(0)}×`;
    },
  },
  {
    category: '存档体积·45笔重叠',
    name: '45 笔部分重叠场景：存档仍 ≤ 24 KiB，往返与渲染一致',
    run() {
      const stamps = makeFortyFiveOverlapStamps(45);
      eq(stamps.length, 45);
      const stats = overlapStats(stamps);
      ok(stats.intersectingPairs >= 20, `45 笔应存在大量交叠，实际相交对 ${stats.intersectingPairs}`);
      ok(stats.partialPairs >= 5, `应存在部分重叠（互不包含），实际 ${stats.partialPairs}`);

      const archive = encodeArchive({ width: 128, height: 128, stamps });
      ok(archive.byteLength <= ARCHIVE_LIMIT_BYTES, `45 笔存档 ${archive.byteLength} B > 24KiB`);
      const decoded = decodeArchive(archive);
      eq(decoded.stamps.length, 45);
      const base = createBaseLayer();
      const got = renderStamps(base.data, decoded.stamps);
      const ref = referenceRenderOpaque(base.data, stamps);
      eq(diffBuffers(got, ref).mismatchedPixels, 0, '45 笔渲染逐像素一致');
      ok(archive.byteLength < ARCHIVE_LIMIT_BYTES / 20, '45 笔命令存档应远低于上限');
      return `交叠对 ${stats.intersectingPairs}（部分重叠 ${stats.partialPairs}、包含 ${stats.containedPairs}）；存档 ${archive.byteLength} B（上限 ${ARCHIVE_LIMIT_BYTES}）；旧全帧 ${naiveSnapshotArchiveBytes(45)} B`;
    },
  },
  {
    category: '边界条件',
    name: '整画布覆盖：128×128 一笔铺满，全像素为该不透明色',
    run() {
      const buf = createBuffer(128, 128, [255, 255, 255, 255]);
      paintRect(buf, 128, 128, rectFromHex(0, 0, 128, 128, '#FF0000'));
      const d = diffBuffers(buf, createBuffer(128, 128, [255, 0, 0, 255]));
      eq(d.mismatchedPixels, 0, '整画布覆盖后不应有任何非红像素');
      return '16384/16384 像素为 (255,0,0,255)';
    },
  },
  {
    category: '边界条件',
    name: '1×1 角点落印：仅 (127,127) 一个像素改变',
    run() {
      const buf = createBuffer(128, 128, [255, 255, 255, 255]);
      paintRect(buf, 128, 128, rectFromHex(127, 127, 1, 1, '#0000FF'));
      eq(JSON.stringify(pixelAt(buf, 127, 127)), '[0,0,255,255]', '右下角点应为蓝');
      eq(JSON.stringify(pixelAt(buf, 126, 127)), '[255,255,255,255]', '左侧相邻像素不变');
      eq(JSON.stringify(pixelAt(buf, 127, 126)), '[255,255,255,255]', '上方相邻像素不变');
      // 蓝色 (0,0,255) 亮度约 29，是该缓冲中唯一的深色像素
      eq(countDarkPixels(buf, 128, 128, 110), 1, '全画布应只有这 1 个深色（蓝）像素');
      return '单像素精确命中右下角，邻域不受影响';
    },
  },
  {
    category: '边界条件',
    name: '越界矩形裁剪：负坐标与右下越界均按画布裁剪且与参考一致',
    run() {
      const white = createBuffer(128, 128, [255, 255, 255, 255]);
      const clips = [
        rectFromHex(-12, -8, 40, 30, '#FF0000'), // 实际覆盖 x0..27 y0..21
        rectFromHex(100, 100, 60, 60, '#00AA00'), // 实际覆盖 x100..127 y100..127
      ];
      const got = renderStamps({ data: white }, clips);
      const ref = referenceRenderOpaque(white, clips);
      eq(diffBuffers(got, ref).mismatchedPixels, 0, '越界裁剪与独立参考不一致');
      eq(JSON.stringify(pixelAt(got, 0, 0)), '[255,0,0,255]', '负坐标矩形左上角裁剪后覆盖 (0,0)');
      eq(JSON.stringify(pixelAt(got, 27, 21)), '[255,0,0,255]', '裁剪后红块最后一个像素');
      eq(JSON.stringify(pixelAt(got, 28, 0)), '[255,255,255,255]', '红块右边界外');
      eq(JSON.stringify(pixelAt(got, 127, 127)), '[0,170,0,255]', '右下越界矩形覆盖角点');
      eq(JSON.stringify(pixelAt(got, 99, 99)), '[255,255,255,255]', '右下矩形外');
      return '两处越界矩形裁剪正确，16384 像素与参考一致';
    },
  },
  {
    category: '边界条件',
    name: '非法输入与损坏存档必须被拒绝（不静默产生错误历史）',
    run() {
      const doc = new SignoffHistory(128, 128, createBaseLayer());
      const mustThrow = (fn, label) => {
        let threw = null;
        try { fn(); } catch (e) { threw = e; }
        ok(threw, `应当拒绝：${label}`);
      };
      mustThrow(() => doc.addStamp({ x: 0, y: 0, w: 0, h: 10, r: 255, g: 0, b: 0 }), 'w=0');
      mustThrow(() => doc.addStamp({ x: 0, y: 0, w: 10, h: -2, r: 255, g: 0, b: 0 }), 'h<0');
      mustThrow(() => doc.addStamp({ x: 1.5, y: 0, w: 10, h: 10 }), '浮点坐标');
      mustThrow(() => doc.addStamp({ x: 0, y: 0, w: 10, h: 10, r: 256, g: 0, b: 0 }), '通道超界');
      mustThrow(() => rectFromHex(0, 0, 1, 1, '#zzzzzz'), '非法颜色');
      eq(doc.stamps.length, 0, '非法落印不得进入历史');

      const good = encodeArchive({ width: 128, height: 128, stamps: [rectFromHex(1, 2, 3, 4, '#123456')] });
      mustThrow(() => decodeArchive(new Uint8Array([1, 2, 3])), '截断存档');
      const badMagic = new Uint8Array(good);
      badMagic[0] = 0x00;
      mustThrow(() => decodeArchive(badMagic), '魔数错误');
      const truncated = good.slice(0, good.length - 3);
      let err = null;
      try { decodeArchive(truncated); } catch (e) { err = e; }
      ok(err instanceof ArchiveFormatError, '长度不一致应抛 ArchiveFormatError');
      return '6 类非法输入/损坏存档均被明确拒绝，历史保持干净';
    },
  },
  {
    category: '边界条件',
    name: '半透明落印的源覆盖合成与手算值一致',
    run() {
      const buf = createBuffer(1, 1, [255, 255, 255, 255]);
      paintRect(buf, 1, 1, { x: 0, y: 0, w: 1, h: 1, r: 255, g: 0, b: 0, a: 128 });
      // sa=128/255，与不透明白底合成：R=255，G=B=127，A=255
      eq(JSON.stringify(Array.from(buf)), '[255,127,127,255]', `半透明合成值实际为 [${Array.from(buf).join(',')}]`);
      return 'a=128 红叠白底 = (255,127,127,255)，合成公式正确';
    },
  },
  {
    category: '边界条件',
    name: '45 笔逐笔撤销到底再逐笔重做：每个中间画面都可重放核验',
    run() {
      const base = createBaseLayer();
      const stamps = makeFortyFiveOverlapStamps(45);
      const doc = new SignoffHistory(128, 128, base);
      doc.loadStamps(stamps);
      const full = doc.render();
      eq(diffBuffers(full, referenceRenderOpaque(base.data, stamps)).mismatchedPixels, 0, '满序列参考一致');

      // 逐笔撤销：每一步都与“剩余命令参考重放”逐像素一致
      for (let i = 44; i >= 0; i -= 1) {
        const popped = doc.undo();
        ok(popped, `第 ${i + 1} 步撤销应有命令`);
        const remaining = stamps.slice(0, i);
        const got = doc.render();
        const ref = referenceRenderOpaque(base.data, remaining);
        const d = diffBuffers(got, ref);
        eq(d.mismatchedPixels, 0, `撤销到剩 ${i} 笔时存在 ${d.mismatchedPixels} 失配`);
      }
      eq(doc.stamps.length, 0, '全部撤销后栈空');
      eq(buffersEqual(doc.render(), base.data), true, '全部撤销后必须逐字节回到原始笔迹底层');

      // 逐笔重做回到满序列
      for (let i = 0; i < 45; i += 1) {
        const redone = doc.redo();
        ok(redone, `第 ${i + 1} 步重做应有命令`);
      }
      eq(doc.stamps.length, 45);
      eq(doc.redoStack.length, 0);
      eq(diffBuffers(doc.render(), full).mismatchedPixels, 0, '全部重做后画面与初始满序列一致');
      return '45 次撤销 × 46 个状态、45 次重做全部逐像素核验通过，撤空后精确回到底层';
    },
  },
  {
    category: '性能',
    name: '重放与存档编码耗时在宽松阈值内（前端交互不卡顿）',
    run() {
      const s32 = makeThirtyTwoStamps();
      const s45 = makeFortyFiveOverlapStamps(45);
      const base = createBaseLayer();
      const r32 = benchmark('render-32', () => renderStamps(base.data, s32), 30);
      const r45 = benchmark('render-45', () => renderStamps(base.data, s45), 30);
      const e45 = benchmark('encode-45', () => encodeArchive({ width: 128, height: 128, stamps: s45 }), 30);
      ok(r45.medianMs < 100, `45 笔重放中位耗时 ${r45.medianMs}ms 超过 100ms`);
      ok(e45.medianMs < 50, `45 笔存档编码中位耗时 ${e45.medianMs}ms 超过 50ms`);
      // 压力：2000 笔重放也应在 500ms 内
      const many = [];
      let seed = 12345;
      const rnd = () => { seed = (Math.imul(seed, 1103515245) + 12345) | 0; return ((seed >>> 0) % 1000) / 1000; };
      for (let i = 0; i < 2000; i += 1) {
        many.push(rectFromHex(Math.floor(rnd() * 100), Math.floor(rnd() * 100), 8 + Math.floor(rnd() * 20), 8 + Math.floor(rnd() * 20), '#336699'));
      }
      const stress = benchmark('render-2000', () => renderStamps(base.data, many), 5);
      ok(stress.medianMs < 500, `2000 笔压力重放 ${stress.medianMs}ms 超过 500ms`);
      return `render32 中位 ${r32.medianMs}ms / best ${r32.bestMs}ms；render45 中位 ${r45.medianMs}ms；encode45 ${e45.medianMs}ms；render2000 ${stress.medianMs}ms`;
    },
  },
];

/** 顺序执行全部检查；任何抛出都捕获为失败结果 */
export function runChecks() {
  return CHECKS.map((c) => {
    try {
      const detail = c.run();
      return { category: c.category, name: c.name, ok: true, detail: typeof detail === 'string' ? detail : '' };
    } catch (e) {
      return { category: c.category, name: c.name, ok: false, detail: e && e.message ? e.message : String(e), error: e };
    }
  });
}
