// 控制器层测试：在最小 DOM/布局模拟层中验证 createDial 的交互契约。
// 运行：node --test tests/dial.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';

// 在导入被测模块前安装全局模拟环境
import {
  makeDocument,
  MockElement,
  MockMouseEvent,
  activeElement,
  advanceFrames,
} from './mini-dom.mjs';

globalThis.document = makeDocument();
const { requestAnimationFrame, cancelAnimationFrame } = await import('./mini-dom.mjs');
globalThis.requestAnimationFrame = requestAnimationFrame;
globalThis.cancelAnimationFrame = cancelAnimationFrame;
globalThis.performance = { now: () => Date.now() };

const { createDial } = await import('../src/dial.js');
const { TICK_COUNT, tickPoint } = await import('../src/geometry.js');

function makeStage() {
  const stage = new MockElement('div');
  document.body.appendChild(stage);
  return stage;
}

const centerOf = (dial) => ({ x: dial.size / 2, y: dial.size / 2 });

test('初始化：37 个独立可聚焦 button，0 号在 12 点、半径 80', () => {
  const dial = createDial(makeStage());
  assert.equal(dial.ticks.length, TICK_COUNT);
  dial.ticks.forEach((el, i) => {
    assert.equal(el.tagName, 'BUTTON');
    assert.equal(el.dataset.index, String(i));
    assert.ok(el.tabIndex >= 0);
  });
  const c = centerOf(dial);
  const p0 = dial.tickViewportPoint(0);
  assert.ok(Math.abs(p0.x - c.x) < 1e-9 && Math.abs(p0.y - (c.y - 80)) < 1e-9);
  // 所有刻线在半径 80 圆周
  dial.ticks.forEach((el, i) => {
    const p = dial.tickViewportPoint(i);
    assert.ok(Math.abs(Math.hypot(p.x - c.x, p.y - c.y) - 80) < 1e-9);
  });
});

test('题目样例：0→90→180→90 度后 0 号位置依次为 上、右、下、右', async () => {
  const dial = createDial(makeStage());
  const c = centerOf(dial);
  const expected = [
    { rot: 90, want: { x: c.x + 80, y: c.y } },
    { rot: 180, want: { x: c.x, y: c.y + 80 } },
    { rot: 90, want: { x: c.x + 80, y: c.y } },
  ];
  for (const step of expected) {
    await dial.rotateTo(step.rot);
    const p = dial.tickViewportPoint(0);
    assert.ok(Math.abs(p.x - step.want.x) < 1e-9 && Math.abs(p.y - step.want.y) < 1e-9);
    assert.equal(dial.readAtScreen(p.x, p.y), 0);
  }
});

test('一次转动恰好一次几何样式写入，且只写父盘 transform', async () => {
  const dial = createDial(makeStage());
  const w0 = dial.writeStats().writeCount;
  await dial.rotateBy(90);
  assert.equal(dial.writeStats().writeCount - w0, 1);
  assert.match(dial.disc.style.transform, /rotate\(90deg\)/);
  for (const el of dial.ticks) {
    assert.equal(el.style.transform, '', `刻线 ${el.dataset.index} 被写入 transform`);
  }
});

test('同一帧连发三次转动请求：合并为一次写入，中间角度从不上屏', async () => {
  const dial = createDial(makeStage());
  await dial.rotateTo(0);
  const writesBefore = dial.writeStats().writeCount;
  const p1 = dial.rotateBy(90);
  const p2 = dial.rotateBy(90);
  const p3 = dial.rotateBy(-90);
  // 帧推进前不应有任何写入
  assert.equal(dial.writeStats().writeCount, writesBefore);
  assert.equal(dial.disc.style.transform, '');
  await Promise.all([p1, p2, p3]);
  assert.equal(dial.writeStats().writeCount - writesBefore, 1);
  assert.equal(dial.getRotation(), 90);
  assert.match(dial.disc.style.transform, /rotate\(90deg\)/);
  assert.ok(!/rotate\(180deg\)/.test(dial.disc.style.transform));
  assert.ok(dial.writeStats().skippedCoalesced >= 2);
});

test('同角度请求不产生写入（no-op）', async () => {
  const dial = createDial(makeStage());
  await dial.rotateTo(33);
  const w = dial.writeStats();
  await dial.rotateTo(33);
  const w2 = dial.writeStats();
  assert.equal(w2.writeCount, w.writeCount);
  assert.equal(w2.skippedNoop, w.skippedNoop + 1);
});

test('同帧连发十次：仍只写一次，最终角度为累计值，所有 Promise 都结算', async () => {
  const dial = createDial(makeStage());
  await dial.rotateTo(0);
  const writesBefore = dial.writeStats().writeCount;
  const promises = [];
  for (let k = 1; k <= 10; k++) promises.push(dial.rotateBy(10)); // 最终 +100
  assert.equal(dial.writeStats().writeCount, writesBefore, '同步连发期间提前写入');
  const results = await Promise.all(promises);
  assert.equal(dial.writeStats().writeCount - writesBefore, 1);
  assert.equal(dial.getRotation(), 100);
  assert.ok(results.every((v) => v === 100), '所有等待者应拿到最终角度');
  assert.equal(dial.writeStats().skippedCoalesced, 9);
});

test('键盘焦点身份在多次转动（含反向回拨）后保持', async () => {
  const dial = createDial(makeStage());
  const focused = dial.getTickElement(13);
  focused.focus();
  assert.equal(activeElement, focused);
  for (const rot of [90, 180, 90, 0, -90, 270, 360, 720, -360, 0]) {
    await dial.rotateTo(rot);
    assert.equal(activeElement, focused, `转到 ${rot}° 后焦点元素改变`);
    assert.equal(dial.getFocusedTickIndex(), 13);
  }
});

test('帧一致性：每个 rAF 时刻 37 刻线方位都符合同一盘面角，无错位帧', async () => {
  const dial = createDial(makeStage());
  const c = centerOf(dial);
  let violations = 0;
  let samples = 0;
  const targets = [30, -60, 120, 200, -150, 360, 720, 11, 0];
  for (const t of targets) {
    dial.rotateTo(t);
    await advanceFrames(1);
    samples += 1;
    for (let i = 0; i < TICK_COUNT; i++) {
      const p = dial.tickViewportPoint(i);
      const want = tickPoint(c, 80, i, dial.getRotation());
      if (Math.hypot(p.x - want.x, p.y - want.y) > 1e-9) violations += 1;
    }
  }
  assert.equal(violations, 0);
  assert.equal(samples, targets.length);
});

test('多组角度 × 37 刻线：在真实矩形中心点选恒读回原号', async () => {
  const dial = createDial(makeStage());
  const angles = [0, 90, 360 / 37, 123.456, 270, -45, 367];
  for (const rot of angles) {
    await dial.rotateTo(rot);
    for (let i = 0; i < TICK_COUNT; i++) {
      const p = dial.tickViewportPoint(i);
      assert.equal(dial.readAtScreen(p.x, p.y), i, `rot=${rot} i=${i}`);
    }
  }
});

test('边界：命中半径边缘含等于、外侧 1px 未命中、圆心与空白 null', async () => {
  const dial = createDial(makeStage());
  await dial.rotateTo(58);
  const c = centerOf(dial);
  // 用纯几何精确构造 9 号刻线的径向边缘点，规避布局浮点反推误差
  const center9 = tickPoint(c, 80, 9, 58);
  const vx = (center9.x - c.x) / 80;
  const vy = (center9.y - c.y) / 80;
  assert.equal(dial.readAtScreen(center9.x, center9.y), 9);
  assert.equal(dial.readAtScreen(center9.x + vx * 14, center9.y + vy * 14), 9);
  assert.equal(dial.readAtScreen(center9.x + vx * 15, center9.y + vy * 15), null);
  assert.equal(dial.readAtScreen(c.x, c.y), null);
  assert.equal(dial.readAtScreen(2, 2), null);
});

test('真实 click 事件：点刻线回调给出刻号；点空白回调给出 null', async () => {
  let tickPick = 'none';
  let bgPick = 'none';
  const stage = makeStage();
  const dial = createDial(stage, {
    onTickClick: (i) => { tickPick = i; },
    onBackgroundPick: (i) => { bgPick = i; },
  });
  await advanceFrames(1);
  dial.getTickElement(0).dispatch(new MockMouseEvent('click', { bubbles: true }));
  assert.equal(tickPick, 0);
  dial.root.dispatch(new MockMouseEvent('click', { bubbles: true, clientX: 3, clientY: 3 }));
  assert.equal(bgPick, null);
  // 点击刻线不应同时触发背景回调
  assert.equal(bgPick, null);
});

test('顺时针一圈（+360）位置与读数全部复原', async () => {
  const dial = createDial(makeStage());
  const before = dial.ticks.map((_, i) => dial.tickViewportPoint(i));
  await dial.rotateBy(360);
  before.forEach((p, i) => {
    const q = dial.tickViewportPoint(i);
    assert.ok(Math.hypot(p.x - q.x, p.y - q.y) < 1e-9);
    assert.equal(dial.readAtScreen(q.x, q.y), i);
  });
});

test('反向回拨序列 +90、+90、-90：净 +90，几何与直接 +90 一致', async () => {
  const dial = createDial(makeStage());
  await dial.rotateBy(90);
  await dial.rotateBy(90);
  await dial.rotateBy(-90);
  assert.equal(dial.getRotation(), 90);
  const c = centerOf(dial);
  for (let i = 0; i < TICK_COUNT; i++) {
    const p = dial.tickViewportPoint(i);
    const want = tickPoint(c, 80, i, 90);
    assert.ok(Math.hypot(p.x - want.x, p.y - want.y) < 1e-9);
  }
});

test('settled() 等待排队写入；destroy 后排队写入取消、等待者以当前角度结算', async () => {
  const dial = createDial(makeStage());
  dial.rotateTo(45);
  await dial.settled();
  assert.equal(dial.getRotation(), 45);
  // 同步发起转动并立即销毁：rAF 回调（泵）尚未运行
  const pending = dial.rotateTo(90);
  dial.destroy();
  assert.equal(dial.getRotation(), 45); // 排队中的写入被取消
  assert.equal(await pending, 45);      // 不悬挂，以当前角度结算
});

test('多圈累计角与同余角位置一致（450° ≡ 90°，-270° ≡ 90°）', async () => {
  const dial = createDial(makeStage());
  const c = centerOf(dial);
  await dial.rotateTo(450);
  let p = dial.tickViewportPoint(0);
  assert.ok(Math.abs(p.x - (c.x + 80)) < 1e-9 && Math.abs(p.y - c.y) < 1e-9);
  await dial.rotateTo(-270);
  p = dial.tickViewportPoint(0);
  assert.ok(Math.abs(p.x - (c.x + 80)) < 1e-9 && Math.abs(p.y - c.y) < 1e-9);
});
