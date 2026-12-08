// Node 集成测试：用最小 2D 上下文桩驱动完整引擎，核验不依赖真实像素
// 读取的全部核心不变量（可见时间、三位置、96 更新合并、提交次数、
// 对照实现必然失败）。像素级断言只在浏览器 tests.html 中运行。
// 运行：node test/node-integration.mjs

import assert from 'node:assert/strict';
import { OffscreenPreview } from '../src/offscreen-preview.js';
import { NaivePreview } from '../src/naive-preview.js';
import { makeLinearKeyframes, samplePose } from '../src/keyframes.js';
import { VirtualScheduler, frameGrid } from './virtual-scheduler.js';

// ---- 最小画布桩：记录 fillRect/drawImage 调用，供计数核验 ----
function createStubCanvas(width, height) {
  const calls = [];
  const ctx = {
    fillStyle: '',
    clearRect: (...a) => calls.push(['clearRect', ...a]),
    fillRect: (...a) => calls.push(['fillRect', ...a]),
    drawImage: (...a) => calls.push(['drawImage', ...a]),
    getImageData: () => ({ data: new Uint8ClampedArray(4) }),
  };
  return {
    width,
    height,
    calls,
    getContext: () => ctx,
  };
}

// OffscreenPreview 里 createOffscreenCanvas 走全局 OffscreenCanvas，
// 在 Node 中提供同构桩（仅本测试进程生效）。
globalThis.OffscreenCanvas = class {
  constructor(w, h) {
    this.width = w;
    this.height = h;
    this.calls = [];
  }
  getContext() {
    const self = this;
    return {
      fillStyle: '',
      clearRect: (...a) => self.calls.push(['clearRect', ...a]),
      fillRect: (...a) => self.calls.push(['fillRect', ...a]),
    };
  }
};

const KEYFRAMES = makeLinearKeyframes({
  rangeMs: 2000,
  stepMs: 200,
  x0: 20,
  x1: 220,
  y: 60,
});
const colorFor = (i) => {
  const h = (n) => n.toString(16).padStart(2, '0');
  return `#${h((i * 37) % 256)}${h((i * 91 + 40) % 256)}${h((i * 173 + 80) % 256)}`;
};

function buildMainScenario(s) {
  const i1 = frameGrid(0, 1000, 100);
  const i2 = frameGrid(1800, 2600, 100);
  const i3 = [3000, 3100, 3200];
  const visibleFrames = [...i1, ...i2, ...i3];
  const updates = [];
  let idx = 0;
  for (const t of visibleFrames) {
    for (let k = 0; k < 2; k++) {
      idx += 1;
      updates.push({ at: t, color: colorFor(idx), index: idx });
    }
  }
  for (let i = 0; i < 32; i++) {
    idx += 1;
    updates.push({ at: 1030 + i * 24, color: colorFor(idx), index: idx });
  }
  for (let i = 0; i < 18; i++) {
    idx += 1;
    updates.push({ at: 2620 + i * 20, color: colorFor(idx), index: idx });
  }
  s.visibility(1000, false);
  s.visibility(1800, true);
  s.visibility(2600, false);
  s.visibility(3000, true);
  for (const t of visibleFrames) s.frame(t);
  for (const u of updates) s.state(u.at, { color: u.color });
  return { visibleFrames, updates };
}

function run(EngineClass) {
  const scheduler = new VirtualScheduler();
  const scenario = buildMainScenario(scheduler);
  const canvas = createStubCanvas(240, 120);
  const engine = new EngineClass({
    target: canvas,
    keyframes: KEYFRAMES,
    now: scheduler.createNowFn(),
  });
  const frames = [];
  scheduler.run({
    onState: (p) => engine.pushState(p),
    onVisibility: (v) => engine.setVisible(v),
    onFrame: () => frames.push({ at: scheduler.now, ...engine.handleFrame() }),
  });
  return { engine, frames, scenario, canvas };
}

let passed = 0;
const check = (name, fn) => {
  fn();
  passed += 1;
  console.log(`  ✔ ${name}`);
};

// ---- 正确实现 ----
const good = run(OffscreenPreview);

check('T2: 共 96 个更新、23 个显示帧', () => {
  assert.equal(good.engine.stats.updatesReceived, 96);
  assert.equal(good.scenario.visibleFrames.length, 23);
});

check('T2: 可见提交恰好 23 次，每检查区间 1 次', () => {
  assert.equal(good.engine.stats.commits, 23);
  assert.equal(good.engine.stats.commitLog.length, 23);
  const drawImages = good.canvas.calls.filter((c) => c[0] === 'drawImage').length;
  assert.equal(drawImages, 23);
});

check('T2: 73 个更新被同帧合并', () => {
  assert.equal(good.engine.stats.updatesCoalesced, 73);
});

check('T2: 暂停前位置 x=120、可见时间 1000', () => {
  const f = good.frames.find((x) => x.at === 1000);
  assert.ok(Math.abs(f.visibleTime - 1000) < 1e-9);
  assert.ok(Math.abs(f.pose.x - 120) < 1e-9);
});

check('T2: 恢复首帧位置仍为 x=120（暂停 800ms 不计入）且强制提交', () => {
  const f = good.frames.find((x) => x.at === 1800);
  assert.ok(Math.abs(f.visibleTime - 1000) < 1e-9);
  assert.ok(Math.abs(f.pose.x - 120) < 1e-9);
  assert.equal(f.committed, true);
});

check('T2: 恢复后末帧 x=200，最终帧 x=220、可见时间 2000', () => {
  const mid = good.frames.find((x) => x.at === 2600);
  assert.ok(Math.abs(mid.pose.x - 200) < 1e-9);
  const end = good.frames.find((x) => x.at === 3200);
  assert.ok(Math.abs(end.visibleTime - 2000) < 1e-9);
  assert.ok(Math.abs(end.pose.x - 220) < 1e-9);
});

check('T2: 隐藏期 0 绘制', () => {
  assert.equal(good.engine.stats.framesWhileHidden, 0);
});

check('T2: 每帧呈现颜色 = 该帧之前最后一个更新', () => {
  const sorted = [...good.scenario.updates].sort((a, b) => a.at - b.at || a.index - b.index);
  for (const f of good.frames) {
    let want = null;
    for (const u of sorted) if (u.at <= f.at) want = u.color;
    assert.equal(f.state.color, want);
  }
});

// ---- 干净帧跳过（小时间线）----
check('T3e: 无更新时仅首帧提交，后续干净帧跳过但位置推进', () => {
  const s = new VirtualScheduler();
  for (const t of frameGrid(0, 400, 100)) s.frame(t);
  const canvas = createStubCanvas(240, 120);
  const engine = new OffscreenPreview({
    target: canvas,
    keyframes: KEYFRAMES,
    now: s.createNowFn(),
  });
  const frames = [];
  s.run({
    onState: () => {},
    onVisibility: () => {},
    onFrame: () => frames.push(engine.handleFrame()),
  });
  assert.equal(engine.stats.commits, 1);
  assert.equal(engine.stats.framesSkippedClean, 4);
  assert.ok(frames[4].pose.x > frames[3].pose.x);
  assert.ok(Math.abs(frames[4].pose.x - samplePose(KEYFRAMES, 400).x) < 1e-9);
});

// ---- 对照实现必须违反约束 ----
const bad = run(NaivePreview);
check('T4: 对照实现绘制次数远超检查区间数（更新即绘制）', () => {
  assert.ok(bad.engine.stats.commits > 23);
  assert.ok(bad.engine.stats.commits >= 96);
});
check('T4: 对照实现恢复位置因墙钟驱动而跳变（不等于 120）', () => {
  const f = bad.frames.find((x) => x.at === 1800);
  assert.ok(Math.abs(f.pose.x - 120) > 1e-9);
});

console.log(`\nNode 集成测试 ${passed} 项全部通过\n`);
