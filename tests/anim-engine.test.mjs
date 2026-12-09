// anim-engine.test.mjs — 渐变中断/反向的连续性测试（跳变量 ≤ 0.002）。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createFadeEngine, easeInOut } from '../src/anim-pack.mjs';
import { createManualRaf, installManualGlobals } from './helpers/dom-shim.mjs';

function makeEngine({ duration = 200, initial = 1 } = {}) {
  const timers = createManualRaf();
  installManualGlobals(timers);
  const state = { opacity: initial };
  const engine = createFadeEngine({
    requestFrame: timers.raf,
    cancelFrame: timers.caf,
    now: timers.now,
    getOpacity: () => state.opacity,
    setOpacity: (v) => {
      state.opacity = v;
    },
  });
  return { timers, engine, state };
}

test('完整淡变：从 0 到 1 平滑收敛', async () => {
  const { timers, engine, state } = makeEngine({ initial: 0 });
  const done = engine.fadeTo(1, 200);
  assert.ok(engine.running);
  timers.flush();
  await done;
  assert.equal(engine.running, false);
  assert.ok(Math.abs(state.opacity - 1) < 1e-12);
});

test('渐变中点反向：中断瞬间同步观测跳变为 0，后续从实际透明度继续', async () => {
  const { timers, engine, state } = makeEngine({ initial: 0 });
  const up = engine.fadeTo(1, 200);
  timers.tick(100); // 走到 50%：easeInOut(0.5) = 0.5
  assert.ok(Math.abs(state.opacity - 0.5) < 1e-12);

  const atInterrupt = state.opacity; // 中断瞬间的实际透明度
  const down = engine.fadeTo(0, 200); // 立即反向
  // fadeTo 同步先 write(from)，输出值必须与中断前完全相等
  assert.equal(Math.abs(state.opacity - atInterrupt), 0, '中断瞬间不得有任何跳变');

  timers.tick(40); // 反向推进 20%
  const expected = atInterrupt + (0 - atInterrupt) * easeInOut(0.2);
  assert.ok(Math.abs(state.opacity - expected) < 1e-12);
  timers.flush();
  await down;
  await up; // 被中断的 Promise 以当时实际透明度 resolve
  assert.ok(Math.abs(state.opacity - 0) < 1e-12);
});

test('多阶段往返：每一次中断的跳变量都 ≤ 0.002（阈值边界核验）', async () => {
  const { timers, engine, state } = makeEngine({ initial: 0 });
  const jumps = [];
  const pattern = [
    [1, 60], [0, 40], [1, 80], [0, 30], [1, 120], [0, 20], [1, 10],
  ];
  for (const [target, advance] of pattern) {
    const before = state.opacity;
    engine.fadeTo(target, 200);
    jumps.push(Math.abs(state.opacity - before)); // 同步采样：新渐变首帧输出 vs 旧实际值
    timers.tick(advance);
  }
  timers.flush();
  for (const j of jumps) {
    assert.ok(j <= 0.002, `跳变量 ${j} 超过 0.002`);
  }
  assert.equal(jumps.every((j) => j === 0), true, '本实现首帧即对齐，跳变严格为 0');
  assert.ok(Math.abs(state.opacity - 1) < 1e-12);
});

test('零时长路径：立即到达目标，不调度任何帧', () => {
  const { timers, engine, state } = makeEngine({ initial: 0.3 });
  assert.equal(timers.frameCount, 0);
  const p = engine.fadeTo(1, 0);
  assert.equal(state.opacity, 1);
  assert.equal(timers.frameCount, 0);
  assert.equal(timers.pendingCount, 0);
  return p;
});

test('取消后再启动：从当前实际透明度继续，无跳变', async () => {
  const { timers, engine, state } = makeEngine({ initial: 0 });
  const p1 = engine.fadeTo(1, 200);
  timers.tick(50);
  const current = state.opacity;
  engine.cancel();
  await p1;
  assert.equal(engine.running, false);
  const before = state.opacity;
  const p2 = engine.fadeTo(0, 200);
  assert.equal(Math.abs(state.opacity - before), 0);
  assert.ok(Math.abs(before - current) < 1e-12);
  timers.flush();
  await p2;
  assert.equal(state.opacity, 0);
});
