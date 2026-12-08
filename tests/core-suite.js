// 共享核心测试套件：纯状态机 / 生命周期 / 竞态顺序 / 边界条件。
// 同一份测试被 Node 入口与浏览器测试页执行，使用 ManualDecoder + 位图替身，
// 完成顺序由测试精确控制，不依赖真实时钟。

import { FrameReader } from '../src/core/frame-reader.js';
import { BitmapRegistry } from '../src/core/bitmap-registry.js';
import { ManualDecoder, nextTicks } from '../src/core/manual-decoder.js';
import { NaiveFrameReader } from '../src/lab/naive-reader.js';
import { createFakeBitmap, createFakeCanvas, makeFrames } from './fakes.js';

function createFixedStack(count, options = {}) {
  const registry = new BitmapRegistry({ label: `core-${count}` });
  const frames = makeFrames(count);
  const decoder = new ManualDecoder({
    frames,
    registry,
    bitmapFactory: (frame) =>
      createFakeBitmap({ index: frame.index, color: frame.color }),
  });
  const canvas = createFakeCanvas();
  const reader = new FrameReader({
    canvas,
    decoder,
    registry,
    frameCount: count,
    ...options.readerOptions,
  });
  return { registry, frames, decoder, canvas, ctx: canvas._ctx, reader };
}

// 让一次 complete() 之后阅读器的 Promise 反应链跑完。
async function completeAndDrain(decoder, index, ticks = 4) {
  const entry = decoder.complete(index);
  await nextTicks(ticks);
  return entry;
}

export function registerCoreTests(h) {
  const { test } = h;

  test('C01 正常顺序：逐帧解码提交，旧位图立即释放，稳态只留当前 1 张', async (assert) => {
    const stack = createFixedStack(6);
    const { reader, decoder, registry, ctx } = stack;

    for (let i = 0; i <= 4; i += 1) {
      const gotoPromise = reader.goto(i);
      await completeAndDrain(decoder, i);
      const result = await gotoPromise;

      assert.equal(result.committed, true, `帧 ${i} 应提交`);
      assert.equal(reader.current.index, i, `current 应为 ${i}`);
      assert.equal(ctx.lastDrawn.index, i, `画布最后绘制的替身应是帧 ${i}`);
      assert.equal(registry.liveCount, 1, `步进后 liveCount 应为 1（预取尚未完成时）`);
      assert.ok(registry.peakLive <= 2, `峰值不得超过 2，实际 ${registry.peakLive}`);
    }

    // 顺序步进 0..4：共创建 5 张，前 4 张在切换时被释放，当前帧 4 保留。
    assert.equal(registry.createdCount, 5);
    assert.equal(registry.closedCount, 4);
    assert.equal(registry.liveCount, 1);
    assert.equal(registry.peakLive, 2, '切换瞬间旧+新并存，峰值应恰好为 2');
    assert.equal(reader.current.index, 4);
    assert.equal(reader.current.entry.bitmap.closed, false);
  });

  test('C02 题面场景A：连续跨过 32 帧 + 逆序迟到完成，最终只属于最后定位，持有<=2', async (assert) => {
    const stack = createFixedStack(32);
    const { reader, decoder, registry, ctx } = stack;

    // 读者在同一个同步 bursts 中连续跨过 0..31 共 32 个帧号。
    const gotoPromises = [];
    for (let i = 0; i < 32; i += 1) {
      gotoPromises.push(reader.goto(i));
    }
    assert.equal(decoder.pendingCount, 32, '32 个解码全部在途');
    assert.equal(reader.navSeq, 32);

    // 完成顺序故意颠倒：最后一次定位的帧 31 最先完成，其余 30..0 全部迟到。
    const completionOrder = [];
    for (let i = 31; i >= 0; i -= 1) {
      await completeAndDrain(decoder, i);
      completionOrder.push(i);
      // 每一步都必须满足内存上限。
      assert.ok(
        registry.peakLive <= 2,
        `完成帧 ${i} 后峰值 ${registry.peakLive} 超过 2`
      );
      assert.ok(
        registry.liveCount <= 2,
        `完成帧 ${i} 后持有 ${registry.liveCount} 超过 2`
      );
    }

    const results = await Promise.all(gotoPromises);

    assert.deepEqual(completionOrder, Array.from({ length: 32 }, (_, k) => 31 - k));
    assert.equal(reader.targetIndex, 31, '最后一次定位是帧 31');
    assert.equal(reader.current.index, 31, '最终当前帧必须是 31');
    assert.equal(ctx.lastDrawn.index, 31, '画布颜色/位图必须属于最后一次定位');
    assert.equal(ctx.drawCalls.length, 1, '只有帧 31 被绘制一次，迟到帧不得上画布');

    assert.equal(registry.createdCount, 32);
    assert.equal(registry.closedCount, 31, '31 张非当前位图全部释放');
    assert.equal(registry.staleClosedCount, 31, '31 张均以迟到过期原因关闭');
    assert.equal(registry.liveCount, 1, '结束时只持有当前帧 1 张');
    assert.equal(registry.peakLive, 2, '过程峰值最多 2 张');

    const finalResult = results[31];
    assert.equal(finalResult.committed, true);
    assert.equal(finalResult.stale, undefined);
    for (let i = 0; i < 31; i += 1) {
      assert.equal(results[i].stale, true, `帧 ${i} 的完成应被判为过期`);
      assert.equal(results[i].committed, false);
    }
  });

  test('C03 题面场景B：切换到 45 帧并颠倒完成顺序（44→0），迟到帧不改画面不滞留', async (assert) => {
    const stack = createFixedStack(45);
    const { reader, decoder, registry, ctx } = stack;

    const gotoPromises = [];
    for (let i = 0; i < 45; i += 1) {
      gotoPromises.push(reader.goto(i));
    }

    const order = [];
    for (let i = 44; i >= 0; i -= 1) {
      await completeAndDrain(decoder, i);
      order.push(i);
      assert.ok(registry.peakLive <= 2, `逆序完成到帧 ${i} 时峰值超限`);
    }
    await Promise.all(gotoPromises);

    assert.deepEqual(order, Array.from({ length: 45 }, (_, k) => 44 - k));
    assert.deepEqual(decoder.completionOrder, order);
    assert.equal(reader.current.index, 44);
    assert.equal(ctx.lastDrawn.index, 44);
    assert.equal(ctx.drawCalls.length, 1, '44 张迟到帧一次都不得绘制');

    assert.equal(registry.createdCount, 45);
    assert.equal(registry.closedCount, 44);
    assert.equal(registry.staleClosedCount, 44);
    assert.equal(registry.liveCount, 1);
    assert.equal(registry.peakLive, 2);

    // 账本中唯一仍被持有的条目必须是帧 44。
    const held = registry.heldEntries();
    assert.equal(held.length, 1);
    assert.equal(held[0].index, 44);
  });

  test('C04 正常步进中旧位图的 close() 确实被调用（释放解码内存）', async (assert) => {
    const stack = createFixedStack(4);
    const { reader, decoder, registry } = stack;
    const bitmaps = [];

    for (let i = 0; i < 4; i += 1) {
      const p = reader.goto(i);
      const bmp = createFakeBitmap({ index: i });
      bitmaps.push(bmp);
      decoder.complete(i, bmp);
      await nextTicks(4);
      await p;
    }

    for (let i = 0; i < 3; i += 1) {
      assert.equal(bitmaps[i].closed, true, `旧帧 ${i} 位图必须 close`);
      assert.equal(bitmaps[i].closeCalls, 1, `帧 ${i} 只能被 close 一次`);
    }
    assert.equal(bitmaps[3].closed, false, '当前帧 3 仍被持有');
    assert.equal(registry.liveCount, 1);
  });

  test('C05 边界：单帧集合，重复定位同一帧走当前帧快路径且不重复解码', async (assert) => {
    const stack = createFixedStack(1);
    const { reader, decoder, registry, ctx } = stack;

    const p1 = reader.goto(0);
    await completeAndDrain(decoder, 0);
    await p1;
    assert.equal(reader.current.index, 0);
    assert.equal(decoder.decodeCalls.length, 1);

    const r2 = await reader.goto(0);
    assert.equal(r2.committed, true);
    assert.equal(r2.source, 'current');
    assert.equal(decoder.decodeCalls.length, 1, '重复定位已显示帧不应再次解码');
    assert.equal(ctx.lastDrawn.index, 0);
    assert.equal(registry.liveCount, 1);
  });

  test('C06 边界：越界 / 非整数帧号被钳制到合法区间', async (assert) => {
    const stack = createFixedStack(5);
    const { reader, decoder } = stack;

    const pNeg = reader.goto(-3);
    await completeAndDrain(decoder, 0);
    const rNeg = await pNeg;
    assert.equal(rNeg.index, 0);
    assert.deepEqual(decoder.decodeCalls[0], 0);

    const pFloat = reader.goto(2.9);
    await completeAndDrain(decoder, 2);
    const rFloat = await pFloat;
    assert.equal(rFloat.index, 2);

    const pOver = reader.goto(99);
    await completeAndDrain(decoder, 4);
    const rOver = await pOver;
    assert.equal(rOver.index, 4);
    assert.equal(reader.current.index, 4);

    const pNaN = reader.goto(Number.NaN);
    await completeAndDrain(decoder, 0);
    const rNaN = await pNaN;
    assert.equal(rNaN.index, 0);
  });

  test('C07 预取：相邻帧预取提升、跨帧导航淘汰预取，全程持有<=2', async (assert) => {
    const stack = createFixedStack(6);
    const { reader, decoder, registry } = stack;
    const bitmaps = new Map();
    const completeWith = async (index) => {
      const bmp = createFakeBitmap({ index });
      bitmaps.set(index, bmp);
      decoder.complete(index, bmp);
      await nextTicks(4);
      return bmp;
    };

    // goto 0 -> 提交；随后自动预取 1。
    let p = reader.goto(0);
    await completeWith(0);
    await p;
    assert.equal(reader.current.index, 0);
    assert.deepEqual(decoder.decodeCalls, [0, 1]);

    await completeWith(1);
    assert.equal(reader.prefetch.index, 1, '帧 1 应成为预取');
    assert.equal(registry.liveCount, 2, '当前 + 预取 = 2');
    assert.equal(registry.peakLive, 2);

    // 定位到预取帧 1：同步提升，旧当前 0 释放。
    p = reader.goto(1);
    const r = await p;
    assert.equal(r.source, 'prefetch');
    assert.equal(reader.current.index, 1);
    assert.equal(bitmaps.get(0).closed, true, '提升后旧当前帧 0 必须释放');
    assert.equal(bitmaps.get(1).closed, false);
    assert.equal(registry.liveCount, 1);

    // 帧 2 预取完成。
    await completeWith(2);
    assert.equal(reader.prefetch.index, 2);
    assert.equal(registry.liveCount, 2);

    // 直接跳到帧 4：预取帧 2 被淘汰释放，解码帧 4。
    p = reader.goto(4);
    assert.equal(bitmaps.get(2).closed, true, '跨帧导航应淘汰预取帧 2');
    await completeWith(4);
    await p;
    assert.equal(reader.current.index, 4);
    assert.equal(bitmaps.get(1).closed, true, '旧当前帧 1 被帧 4 替换后释放');
    assert.equal(registry.peakLive, 2);

    // 帧 5 预取完成后稳态为 current4 + prefetch5 = 2。
    await completeWith(5);
    assert.equal(reader.prefetch.index, 5);
    assert.equal(registry.liveCount, 2);
    assert.ok(registry.peakLive <= 2);
  });

  test('C08 快速 前/后/回 切换：在途旧解码全部过期关闭，画面回到最新定位', async (assert) => {
    const stack = createFixedStack(10);
    const { reader, decoder, registry, ctx } = stack;

    let p = reader.goto(0);
    await completeAndDrain(decoder, 0);
    await p;
    const frame0Bitmap = reader.current.entry.bitmap;

    // 同步连点：1 -> 2 -> 回到 0（帧 0 仍是当前帧，走快路径重绘）。
    const p1 = reader.goto(1);
    const p2 = reader.goto(2);
    const p0again = reader.goto(0);
    await p0again;
    assert.equal(reader.targetIndex, 0);
    assert.equal(reader.current.index, 0);
    assert.equal(ctx.lastDrawn.index, 0);

    // 迟到的 2、1 完成，均须关闭。
    await completeAndDrain(decoder, 2);
    await completeAndDrain(decoder, 1);
    await Promise.allSettled([p1, p2]);

    assert.equal(registry.staleClosedCount, 2);
    assert.equal(registry.liveCount, 1);
    assert.equal(frame0Bitmap.closed, false, '最初的当前帧 0 始终保留');
    assert.equal(ctx.lastDrawn.index, 0, '画布最终仍是帧 0');
  });

  test('C09 dispose 释放当前/预取，且 dispose 后迟到的在途位图也会关闭', async (assert) => {
    const stack = createFixedStack(4);
    const { reader, decoder, registry } = stack;

    // 提交 0，预取 1 完成（持有 2 张）。
    let p0 = reader.goto(0);
    await completeAndDrain(decoder, 0);
    await p0;
    await completeAndDrain(decoder, 1);
    assert.equal(registry.liveCount, 2);

    // 再发起帧 2 的解码但不完成，然后 dispose。
    const p2 = reader.goto(2);
    reader.dispose();
    assert.equal(registry.liveCount, 0, 'dispose 同步释放当前与预取');

    // 预取 1 的 Promise 反应与在途帧 2 随后完成：都不得留下位图。
    await completeAndDrain(decoder, 2, 6);
    await Promise.allSettled([p2]);
    await nextTicks(6);

    assert.equal(registry.liveCount, 0);
    assert.equal(registry.createdCount, 3, '帧 0/1/2 各产出一张');
    assert.equal(registry.closedCount, 3);
    assert.ok(registry.peakLive <= 2);
  });

  test('C10 解码失败被捕获且不阻塞后续定位（错误边界）', async (assert) => {
    const stack = createFixedStack(4);
    const { reader, decoder, registry } = stack;

    const p0 = reader.goto(0);
    decoder.fail(0, new Error('synthetic decode failure'));
    await nextTicks(4);
    const r0 = await p0;
    assert.equal(r0.committed, false);
    assert.ok(r0.error, '应把错误带回调用方');
    assert.equal(reader.stats.decodeErrors, 1);
    assert.equal(registry.liveCount, 0, '失败路径没有产出位图');

    const p1 = reader.goto(1);
    await completeAndDrain(decoder, 1);
    const r1 = await p1;
    assert.equal(r1.committed, true);
    assert.equal(reader.current.index, 1);
    assert.equal(registry.liveCount, 1, '失败后阅读器仍可正常工作');
  });

  test('C11 基线对照：朴素实现跑 32 帧 FIFO 完成——颜色正确但 32 张位图全滞留（题面缺陷复现）', async (assert) => {
    const registry = new BitmapRegistry({ label: 'naive-32' });
    const frames = makeFrames(32);
    const decoder = new ManualDecoder({
      frames,
      registry,
      bitmapFactory: (f) => createFakeBitmap({ index: f.index, color: f.color }),
    });
    const canvas = createFakeCanvas();
    const naive = new NaiveFrameReader({ canvas, decoder, registry, frameCount: 32 });

    const promises = [];
    for (let i = 0; i < 32; i += 1) promises.push(naive.goto(i));
    for (let i = 0; i < 32; i += 1) {
      decoder.complete(i);
      await nextTicks(4);
    }
    await Promise.all(promises);

    // 与题面一致：最后完成的是帧 31，所以最终颜色/画面“正确”。
    assert.equal(naive.current.index, 31);
    assert.equal(canvas._ctx.lastDrawn.index, 31);
    // 但 32 张已完成位图全部仍在内存中，且没有任何 close。
    assert.equal(naive.bitmapCache.size, 32);
    assert.equal(registry.liveCount, 32);
    assert.equal(registry.closedCount, 0);
    const allOpen = Array.from(naive.bitmapCache.values()).every(
      (held) => held.entry.bitmap.closed === false
    );
    assert.ok(allOpen, '朴素实现不应释放任何位图');
  });

  test('C12 基线对照：朴素实现跑 45 帧逆序完成——最终画面被帧 0 覆盖且 45 张滞留（测试判别力）', async (assert) => {
    const registry = new BitmapRegistry({ label: 'naive-45' });
    const frames = makeFrames(45);
    const decoder = new ManualDecoder({
      frames,
      registry,
      bitmapFactory: (f) => createFakeBitmap({ index: f.index, color: f.color }),
    });
    const canvas = createFakeCanvas();
    const naive = new NaiveFrameReader({ canvas, decoder, registry, frameCount: 45 });

    const promises = [];
    for (let i = 0; i < 45; i += 1) promises.push(naive.goto(i));
    for (let i = 44; i >= 0; i -= 1) {
      decoder.complete(i);
      await nextTicks(4);
    }
    await Promise.all(promises);

    // 最后完成的是帧 0 -> 朴素实现把错误画面留在画布上。
    assert.equal(naive.targetIndex, 44, '用户最后一次定位是 44');
    assert.equal(naive.current.index, 0, '但画布被迟到的帧 0 占据');
    assert.equal(canvas._ctx.lastDrawn.index, 0);
    assert.equal(naive.bitmapCache.size, 45);
    assert.equal(registry.liveCount, 45);
    assert.equal(registry.closedCount, 0);
  });
}
