'use strict';

const test = require('node:test');
const assert = require('node:assert');
const { boot, shutdown } = require('./harness.js');

test.after(shutdown);

let shared = null;

async function api() {
  if (!shared) shared = await boot();
  return shared;
}

async function openAt(page, baseUrl, startPos) {
  const url = baseUrl + (startPos === undefined ? '' : '?pos=' + startPos);
  await page.goto(url);
  return { page, baseUrl, startPos: startPos === undefined ? 0 : startPos };
}

async function trackGeometry(page) {
  const rect = await page.rect('#track');
  assert.ok(rect && rect.width > 0, '轨道应可见且有宽度');
  return {
    y: rect.top + rect.height / 2,
    xFor: (pos) => rect.left + (pos / 100) * rect.width,
  };
}

// 按目标编号列表 → 像素横坐标列表；途经位置都真实进入拖动过程。
function xsFor(geo, positions) {
  return positions.map((p) => geo.xFor(p));
}

test.describe('回放拖动定位', () => {
  test('正常：三次拖动（每次 2–12 个不同位置）后 后退/后退/前进 依次落回正确位置', async () => {
    const { page, baseUrl } = await api();
    await openAt(page, baseUrl, 0);
    const geo = await trackGeometry(page);

    const before = await page.snapshot();
    assert.deepStrictEqual(
      { readout: before.readout, pos: before.posParam },
      { readout: 0, pos: '0' },
      '初始读数与地址栏应为起始编号 0',
    );

    // 三次拖动，每次中间经过的位置都不同（2–12 个，全部相异）。
    const gestures = [
      [4, 18, 33],          // 3 个
      [60, 45, 72, 88],     // 4 个
      [25, 9, 51, 64, 12],  // 5 个
    ];

    const traces = [];
    let prevHistLen = before.historyLength;
    for (const positions of gestures) {
      const xs = xsFor(geo, positions);
      const trace = await page.drag(xs, { y: geo.y });
      traces.push(trace.map((t) => t.readout));

      // 拖动期间：读数与地址栏一致，且依次真的显示每一步经过的位置。
      // 同时 history.length 在拖动过程中必须保持不变——预览绝不新增历史。
      trace.forEach((t, i) => {
        assert.strictEqual(t.readout, positions[i], `第 ${i + 1} 个途经位置应实时显示为 ${positions[i]}`);
        assert.strictEqual(Number(t.posParam), positions[i], `地址栏应与读数同步（应为 ${positions[i]}）`);
        assert.strictEqual(t.historyLength, prevHistLen, '拖动进行中 history.length 不得变化');
      });

      // 同一手势内的途经读数确实是不同位置（2–12 个不同的下界要求）。
      assert.ok(new Set(trace.map((t) => t.readout)).size >= 2, '一次拖动应经过至少 2 个不同位置');

      // 松手后的落点 = 最后一次途经位置。
      const released = await page.snapshot();
      assert.strictEqual(released.readout, positions[positions.length - 1], '松手后读数应为最终落点');
      assert.strictEqual(Number(released.posParam), positions[positions.length - 1], '松手后地址栏应为最终落点');

      // 每次完成的手势恰好新增 1 项历史。
      assert.strictEqual(released.historyLength, prevHistLen + 1, '每次拖动应恰好新增 1 项历史');
      prevHistLen = released.historyLength;
    }

    const landings = gestures.map((g) => g[g.length - 1]); // [33, 88, 12]
    const afterThree = await page.snapshot();
    assert.strictEqual(afterThree.readout, landings[2]);

    // 三次手势合计恰好新增 3 项历史（题面上界为 ≤3）。
    const grew = afterThree.historyLength - before.historyLength;
    assert.strictEqual(grew, 3, `三次拖动应合计新增 3 项历史，实际 ${grew}`);

    // 后退 → 第二次松手；后退 → 第一次松手；前进 → 第二次松手。
    const b1 = await page.back();
    assert.strictEqual(b1.readout, landings[1], '第一次后退应回到第二次松手位置');
    assert.strictEqual(Number(b1.posParam), landings[1], '地址栏应与读数一致（第二次松手位置）');

    const b2 = await page.back();
    assert.strictEqual(b2.readout, landings[0], '第二次后退应回到第一次松手位置');
    assert.strictEqual(Number(b2.posParam), landings[0], '地址栏应与读数一致（第一次松手位置）');

    const f1 = await page.forward();
    assert.strictEqual(f1.readout, landings[1], '前进应再次回到第二次松手位置');
    assert.strictEqual(Number(f1.posParam), landings[1], '地址栏应与读数一致（第二次松手位置）');
  });

  test('边界：每手势恰好 2 个不同位置（下界）', async () => {
    const { page, baseUrl } = await api();
    await openAt(page, baseUrl, 0);
    const geo = await trackGeometry(page);
    const before = await page.snapshot();

    const gestures = [[10, 40], [70, 90], [20, 50]];
    let prevHistLen = before.historyLength;
    for (const positions of gestures) {
      const trace = await page.drag(xsFor(geo, positions), { y: geo.y });
      assert.deepStrictEqual(trace.map((t) => t.readout), positions, '途经位置应逐个实时显示');
      trace.forEach((t, i) => {
        assert.strictEqual(Number(t.posParam), positions[i]);
        assert.strictEqual(t.historyLength, prevHistLen, '拖动进行中 history.length 不得变化');
      });
      const released = await page.snapshot();
      assert.strictEqual(released.historyLength, prevHistLen + 1, '每次拖动恰好新增 1 项历史');
      prevHistLen = released.historyLength;
    }
    const after = await page.snapshot();
    assert.strictEqual(after.historyLength - before.historyLength, 3, '三手势应合计新增 3 项历史');

    const b1 = await page.back();
    assert.strictEqual(b1.readout, 90, '第一次后退回第二次落点');
    assert.strictEqual(Number(b1.posParam), 90);
    const b2 = await page.back();
    assert.strictEqual(b2.readout, 40, '第二次后退回第一次落点');
    assert.strictEqual(Number(b2.posParam), 40);
    const f1 = await page.forward();
    assert.strictEqual(f1.readout, 90, '前进回第二次落点');
    assert.strictEqual(Number(f1.posParam), 90);
  });

  test('边界：每手势恰好 12 个不同位置（上界）', async () => {
    const { page, baseUrl } = await api();
    await openAt(page, baseUrl, 0);
    const geo = await trackGeometry(page);
    const before = await page.snapshot();

    const g1 = [3, 9, 15, 21, 27, 33, 39, 45, 51, 57, 63, 69];
    const g2 = [12, 20, 28, 36, 44, 52, 60, 68, 76, 84, 92, 98];
    const g3 = [11, 17, 23, 29, 35, 41, 47, 53, 59, 65, 71, 77];
    let prevHistLen = before.historyLength;
    for (const positions of [g1, g2, g3]) {
      assert.strictEqual(new Set(positions).size, 12);
      const trace = await page.drag(xsFor(geo, positions), { y: geo.y });
      assert.deepStrictEqual(trace.map((t) => t.readout), positions, '12 个途经位置应逐个实时显示');
      trace.forEach((t, i) => {
        assert.strictEqual(Number(t.posParam), positions[i]);
        assert.strictEqual(t.historyLength, prevHistLen, '拖动进行中 history.length 不得变化');
      });
      const released = await page.snapshot();
      assert.strictEqual(released.historyLength, prevHistLen + 1, '每次拖动恰好新增 1 项历史');
      prevHistLen = released.historyLength;
    }
    const after = await page.snapshot();
    assert.strictEqual(after.historyLength - before.historyLength, 3, '三手势应合计新增 3 项历史');

    const b1 = await page.back();
    assert.strictEqual(b1.readout, 98);
    const b2 = await page.back();
    assert.strictEqual(b2.readout, 69);
    const f1 = await page.forward();
    assert.strictEqual(f1.readout, 98);
  });

  test('边界：从不同起始编号重放（0/37/100/中间起始），途经位置在拖动期间真实显示', async () => {
    const { page, baseUrl } = await api();
    const starts = [0, 37, 100, 55];
    for (const start of starts) {
      await openAt(page, baseUrl, start);
      const geo = await trackGeometry(page);
      const s0 = await page.snapshot();
      assert.strictEqual(s0.readout, start, `起始编号 ${start} 应显示为读数`);
      assert.strictEqual(Number(s0.posParam), start, `起始编号 ${start} 应写入地址栏`);

      const before = await page.snapshot();
      const gestures = [[start, 10, 20], [40, 55, 70], [30, 15, 80]];
      let prevHistLen = before.historyLength;
      for (const positions of gestures) {
        const trace = await page.drag(xsFor(geo, positions), { y: geo.y });
        assert.deepStrictEqual(trace.map((t) => t.readout), positions, `起始 ${start}：途经位置应在拖动期间显示`);
        trace.forEach((t, i) => {
          assert.strictEqual(Number(t.posParam), positions[i], `起始 ${start}：途经地址栏应与读数一致`);
          assert.strictEqual(t.historyLength, prevHistLen, `起始 ${start}：拖动进行中 history.length 不得变化`);
        });
        const released = await page.snapshot();
        assert.strictEqual(released.historyLength, prevHistLen + 1, `起始 ${start}：每次拖动恰好新增 1 项历史`);
        prevHistLen = released.historyLength;
      }
      const after = await page.snapshot();
      assert.strictEqual(after.historyLength - before.historyLength, 3, `起始 ${start}：三手势合计新增 3 项`);

      const b1 = await page.back();
      assert.strictEqual(b1.readout, 70, `起始 ${start}：第一次后退回第二次落点`);
      const b2 = await page.back();
      assert.strictEqual(b2.readout, 20, `起始 ${start}：第二次后退回第一次落点`);
      const f1 = await page.forward();
      assert.strictEqual(f1.readout, 70, `起始 ${start}：前进回第二次落点`);
    }
  });

  test('边界：原地松手（只经过 1 个位置）不额外堆积历史，也不破坏历史栈', async () => {
    const { page, baseUrl } = await api();
    await openAt(page, baseUrl, 40);
    const geo = await trackGeometry(page);
    const before = await page.snapshot();

    // 在当前位置按下并原地抬起。
    await page.mouse('mousePressed', geo.xFor(40), geo.y);
    const trace0 = await page.snapshot();
    assert.strictEqual(trace0.readout, 40, '按下即应显示当前位置');
    await page.mouse('mouseReleased', geo.xFor(40), geo.y);
    await page.waitAnimationFrames(1);
    const after = await page.snapshot();
    assert.strictEqual(after.readout, 40);
    assert.strictEqual(after.historyLength, before.historyLength, '原地松手（落点与拖动前相同）不应新增历史');

    // 再做一次 3 位置拖动，历史导航仍可用。
    const trace = await page.drag([60, 20, 45].map(geo.xFor), { y: geo.y });
    assert.deepStrictEqual(trace.map((t) => t.readout), [60, 20, 45]);
    await page.waitAnimationFrames(1);
    const b1 = await page.back();
    assert.strictEqual(b1.readout, 40, '后退应回拖动前的落点');
    const f1 = await page.forward();
    assert.strictEqual(f1.readout, 45, '前进应回这次拖动落点');
  });

  test('边界：无中间停顿的连续快速拖动仍各只落一项历史', async () => {
    const { page, baseUrl } = await api();
    await openAt(page, baseUrl, 0);
    const geo = await trackGeometry(page);
    const before = await page.snapshot();

    const gestures = [[5, 30, 55], [80, 65], [12, 24, 36]];
    for (const positions of gestures) {
      await page.drag(xsFor(geo, positions), { y: geo.y, settleFrames: 0, moveDelay: 0 });
    }
    await page.waitAnimationFrames(2);
    const after = await page.snapshot();
    assert.strictEqual(after.historyLength - before.historyLength, 3, `快速拖动三手势应恰好新增 3 项历史，实际 ${after.historyLength - before.historyLength}`);

    // 快速拖动后，真实落点仍正确（读取当前页状态与地址栏一致）。
    assert.strictEqual(Number(after.posParam), after.readout);
    const b1 = await page.back();
    assert.strictEqual(b1.readout, 65);
    assert.strictEqual(Number(b1.posParam), 65);
    const b2 = await page.back();
    assert.strictEqual(b2.readout, 55);
    assert.strictEqual(Number(b2.posParam), 55);
    const f1 = await page.forward();
    assert.strictEqual(f1.readout, 65);
  });

  test('非拖动点击不新增历史（点击轨道空白处不等于一次拖动）', async () => {
    const { page, baseUrl } = await api();
    await openAt(page, baseUrl, 10);
    const geo = await trackGeometry(page);

    // 一次真正的拖动，建立可回退的历史项。
    await page.drag([20, 40].map(geo.xFor), { y: geo.y });
    await page.waitAnimationFrames(1);
    const mid = await page.snapshot();

    // 在轨道上做一次点击（按下→抬起，未移动）：这本身是一次“拖动”，会落一个落点，
    // 但它等价于把当前位置定位到点击点，不应产生超过 1 项历史。
    const beforeClick = await page.snapshot();
    await page.mouse('mousePressed', geo.xFor(40), geo.y);
    await page.mouse('mouseReleased', geo.xFor(40), geo.y);
    await page.waitAnimationFrames(1);
    const afterClick = await page.snapshot();
    assert.strictEqual(afterClick.readout, 40);
    // 点击点正好是当前落点 → 不新增历史。
    assert.strictEqual(afterClick.historyLength, beforeClick.historyLength, '点在当前位置不应新增历史');
    // 点在其他位置则恰好新增 1 项。
    await page.mouse('mousePressed', geo.xFor(70), geo.y);
    await page.mouse('mouseReleased', geo.xFor(70), geo.y);
    await page.waitAnimationFrames(1);
    const afterClick2 = await page.snapshot();
    assert.strictEqual(afterClick2.readout, 70);
    assert.strictEqual(afterClick2.historyLength, afterClick.historyLength + 1, '点击到新位置恰好新增 1 项');
  });
});
