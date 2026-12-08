// Node 冒烟测试：只覆盖不依赖 DOM 的纯模块（关键帧插值、可见时钟、
// 虚拟调度器）。完整画布/像素核验在浏览器 tests.html 中运行。
// 运行：node test/node-smoke.mjs

import assert from 'node:assert/strict';
import { samplePose, makeLinearKeyframes } from '../src/keyframes.js';
import { VisibleClock } from '../src/visible-clock.js';
import { VirtualScheduler, frameGrid } from './virtual-scheduler.js';

let passed = 0;
const check = (name, fn) => {
  fn();
  passed++;
  console.log(`  ✔ ${name}`);
};

const kf = makeLinearKeyframes({ rangeMs: 2000, stepMs: 200, x0: 20, x1: 220, y: 60 });

check('插值：中点位置线性正确', () => {
  const p = samplePose(kf, 1000);
  assert.ok(Math.abs(p.x - 120) < 1e-9);
  assert.equal(p.y, 60);
});

check('插值：区间外钳制到首/末帧，不外推', () => {
  assert.equal(samplePose(kf, -50).x, 20);
  const end = samplePose(kf, 9999);
  assert.equal(end.t, 2000);
  assert.equal(end.x, 220);
});

check('可见时钟：隐藏期间冻结，恢复后从冻结点继续', () => {
  let t = 0;
  const clock = new VisibleClock(() => t, true);
  t = 1000; clock.tick(t);
  assert.equal(clock.visibleTime, 1000);
  clock.setVisible(false, t);
  t = 1800; clock.tick(t); // 隐藏 800ms
  assert.equal(clock.visibleTime, 1000);
  clock.setVisible(true, t);
  t = 2600; clock.tick(t); // 再可见 800ms
  assert.equal(clock.visibleTime, 1800);
});

check('可见时钟：零时长隐藏-恢复不丢时间', () => {
  let t = 0;
  const clock = new VisibleClock(() => t, true);
  t = 300;
  clock.setVisible(false, t);
  clock.setVisible(true, t);
  clock.tick(t);
  assert.equal(clock.visibleTime, 300);
});

check('虚拟调度器：同时刻事件顺序为 可见性→状态→帧', () => {
  const s = new VirtualScheduler();
  const order = [];
  s.visibility(10, false).state(10, {}).frame(10).frame(5);
  s.run({
    onState: () => order.push('state'),
    onVisibility: () => order.push('vis'),
    onFrame: () => order.push('frame'),
  });
  assert.deepEqual(order, ['frame', 'vis', 'state', 'frame']);
});

check('frameGrid 两端包含', () => {
  assert.deepEqual(frameGrid(0, 250, 100), [0, 100, 200, 250]);
});

console.log(`\nNode 冒烟测试 ${passed} 项全部通过\n`);
