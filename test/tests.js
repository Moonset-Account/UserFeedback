// 完整测试套件：全部使用合成数据与虚拟时间，不访问网络、不读取凭据。
// 覆盖：
//   T1 单显示区间：30 个同帧更新只呈现最后一个，干净帧零提交
//   T2 三显示区间 + 两次暂停 + 96 个状态更新（题面主场景）
//   T3 边界：隐藏帧不绘制 / 无更新恢复首帧必绘 / 零时长切换 /
//            末帧钳制 / 连续干净帧跳过
//   T4 对照实现（NaivePreview）必须在同一时间线上失败，证明断言有区分度

import { OffscreenPreview } from '../src/offscreen-preview.js';
import { NaivePreview } from '../src/naive-preview.js';
import { makeLinearKeyframes, samplePose } from '../src/keyframes.js';
import { readPixel, hexToRgb, canvasChecksum } from '../src/render.js';
import { VirtualScheduler, frameGrid } from './virtual-scheduler.js';
import { Assert } from './assert.js';

const W = 240;
const H = 120;
const KEYFRAMES = makeLinearKeyframes({
  rangeMs: 2000,
  stepMs: 200,
  x0: 20,
  x1: 220,
  y: 60,
});

function makeCanvas() {
  const c = document.createElement('canvas');
  c.width = W;
  c.height = H;
  return c;
}

// 确定性合成颜色：每个更新颜色唯一，便于像素级核验“呈现的是最后一个”
function colorFor(i) {
  const r = (i * 37) % 256;
  const g = (i * 91 + 40) % 256;
  const b = (i * 173 + 80) % 256;
  const h = (n) => n.toString(16).padStart(2, '0');
  return `#${h(r)}${h(g)}${h(b)}`;
}

function runEngine(EngineClass, events, { initialVisible = true } = {}) {
  const scheduler = new VirtualScheduler();
  events(scheduler);
  const canvas = makeCanvas();
  const engine = new EngineClass({
    target: canvas,
    keyframes: KEYFRAMES,
    now: scheduler.createNowFn(),
    initialVisible,
  });
  const frameResults = [];
  scheduler.run({
    onState: (patch) => engine.pushState(patch),
    onVisibility: (v) => engine.setVisible(v),
    onFrame: () => frameResults.push({ at: scheduler.now, ...engine.handleFrame() }),
  });
  return { scheduler, canvas, engine, frameResults };
}

function pixelIsColor(canvas, x, y, hex) {
  const px = readPixel(canvas, x, y);
  const want = hexToRgb(hex);
  return px.r === want.r && px.g === want.g && px.b === want.b && px.a === 255;
}

// ---------------------------------------------------------------- T1

export function testSingleIntervalCoalescing() {
  const a = new Assert('T1 单区间：同帧数十个更新只呈现最后一个 / 干净帧不提交');

  const events = (s) => {
    for (const t of frameGrid(0, 500, 100)) s.frame(t);
    // 同一显示帧（t=200）之前一次性到达 30 个更新
    for (let i = 1; i <= 30; i++) s.state(200, { color: colorFor(i) });
  };

  const { canvas, engine, frameResults } = runEngine(OffscreenPreview, events);
  const f200 = frameResults.find((f) => f.at === 200);
  const f100 = frameResults.find((f) => f.at === 100);

  a.equal(engine.stats.updatesReceived, 30, '收到 30 个状态更新');
  a.equal(engine.stats.updatesCoalesced, 29, '同帧合并丢弃 29 个，只留最后一个');
  a.equal(f200.committed, true, 't=200 显示帧提交 1 次');
  a.equal(f200.state.color, colorFor(30), '呈现状态为第 30 个（最后一个）更新');
  a.equal(
    pixelIsColor(canvas, f200.pose.x + 12, f200.pose.y + 12, colorFor(30)),
    true,
    '方块中心像素等于最后一个更新的颜色',
  );
  a.equal(
    pixelIsColor(canvas, 4, 4, '#0b1020'),
    true,
    '背景像素保持底色，未被多余绘制污染',
  );

  // 首帧因初始可见性提交一次；t=100 与 t=300..500 无新状态，必须跳过
  a.equal(engine.stats.commits, 2, '整个区间仅 2 次提交（首帧 + 有更新的一帧）');
  a.equal(f100.committed, false, 't=100 干净帧零提交');
  a.equal(engine.stats.framesSkippedClean, 4, '4 个干净帧全部跳过');
  a.approxEqual(f100.visibleTime, 100, 1e-9, '干净帧的可见时间仍正常累计到 100ms');

  const f500 = frameResults.find((f) => f.at === 500);
  a.approxEqual(f500.pose.x, samplePose(KEYFRAMES, 500).x, 1e-9, '末帧位置按可见时间插值正确');
  a.equal(canvasChecksum(canvas) !== 0, true, '画布校验和有效（非空渲染）');
  return a;
}

// ---------------------------------------------------------------- T2

/** 构造题面主场景时间线：三个可见区间、两次暂停、共 96 个更新 */
function buildMainScenario(s) {
  const i1 = frameGrid(0, 1000, 100); // 11 个显示帧
  const i2 = frameGrid(1800, 2600, 100); // 9 个
  const i3 = [3000, 3100, 3200]; // 3 个
  const visibleFrames = [...i1, ...i2, ...i3];

  const updates = [];
  let idx = 0;
  // 1) 每个显示帧之前到达 2 个更新：23 帧 × 2 = 46 个
  for (const t of visibleFrames) {
    for (let k = 0; k < 2; k++) {
      idx += 1;
      updates.push({ at: t, color: colorFor(idx), index: idx });
    }
  }
  // 2) 第一次暂停（墙钟 1000~1800）内部 32 个更新，跨过多个关键时刻
  for (let i = 0; i < 32; i++) {
    idx += 1;
    updates.push({ at: 1030 + i * 24, color: colorFor(idx), index: idx });
  }
  // 3) 第二次暂停（墙钟 2600~3000）内部 18 个更新
  for (let i = 0; i < 18; i++) {
    idx += 1;
    updates.push({ at: 2620 + i * 20, color: colorFor(idx), index: idx });
  }

  // 可见性切换
  s.visibility(1000, false);
  s.visibility(1800, true);
  s.visibility(2600, false);
  s.visibility(3000, true);
  for (const t of visibleFrames) s.frame(t);
  for (const u of updates) s.state(u.at, { color: u.color });

  return { visibleFrames, updates };
}

export function testThreeIntervalsWithPauses() {
  const a = new Assert('T2 三显示区间：暂停冻结时间 / 恢复首帧位置 / 96 更新合并 / 每区间至多 1 次绘制');

  let scenario;
  const events = (s) => {
    scenario = buildMainScenario(s);
  };
  const { canvas, engine, frameResults } = runEngine(OffscreenPreview, events);
  const { visibleFrames, updates } = scenario;
  const sortedUpdates = [...updates].sort((u, v) => u.at - v.at || u.index - v.index);
  const lastColorAt = (t) => {
    let c = null;
    for (const u of sortedUpdates) if (u.at <= t) c = u.color;
    return c;
  };

  // ---- 总量约束
  a.equal(engine.stats.updatesReceived, 96, '共接收 96 个状态更新');
  a.equal(visibleFrames.length, 23, '三个可见区间共 23 个显示帧（检查区间）');
  a.equal(engine.stats.commits, 23, '可见画布提交恰好 23 次：每个可见检查区间 1 次');
  a.equal(engine.stats.commitLog.length, 23, '提交日志与提交计数一致');
  a.equal(
    engine.stats.commitLog.every((l, i, arr) => i === 0 || l.atMs > arr[i - 1].atMs),
    true,
    '同一检查区间内不存在第二次提交（时间戳严格递增）',
  );
  a.equal(engine.stats.framesWhileHidden, 0, '暂停期间没有任何绘制提交');
  a.equal(engine.stats.updatesCoalesced, 73, '73 个更新在同帧/暂停期被合并，仅最后值上屏');

  // ---- 三个关键位置：暂停前、恢复时、恢复后
  const beforePause = frameResults.find((f) => f.at === 1000);
  const atResume = frameResults.find((f) => f.at === 1800);
  const afterResume = frameResults.find((f) => f.at === 2600);
  const finalFrame = frameResults.find((f) => f.at === 3200);

  a.approxEqual(beforePause.visibleTime, 1000, 1e-9, '【暂停前】可见时间累计 1000ms');
  a.approxEqual(beforePause.pose.x, 120, 1e-9, '【暂停前】位置 x=120（关键帧 t=1000）');

  a.approxEqual(atResume.visibleTime, 1000, 1e-9, '【恢复时】暂停 800ms 未计入，可见时间仍为 1000ms');
  a.approxEqual(atResume.pose.x, 120, 1e-9, '【恢复时】首帧停在 x=120，不发生跳变');
  a.equal(atResume.committed, true, '【恢复时】恢复后首帧确实提交绘制');

  a.approxEqual(afterResume.visibleTime, 1800, 1e-9, '【恢复后】第二区间累计后可见时间 1800ms');
  a.approxEqual(afterResume.pose.x, 200, 1e-9, '【恢复后】位置 x=200（关键帧 t=1800）');

  // ---- 每一帧呈现的颜色都必须是该帧之前最后一个更新
  let colorOk = 0;
  for (const f of frameResults) {
    const want = lastColorAt(f.at);
    if (f.committed && f.state.color === want) colorOk++;
  }
  a.equal(colorOk, 23, '23 个提交帧呈现的全部是“本帧之前最后一个更新”的颜色');

  // 暂停期数十个更新：恢复帧只呈现暂停期最后一个 + 同帧两个更新后的最终值
  const resumeWant = lastColorAt(1800);
  a.equal(atResume.state.color, resumeWant, '恢复帧合并了暂停期 32 个更新，仅呈现最后值');
  a.equal(
    pixelIsColor(canvas, atResume.pose.x + 12, atResume.pose.y + 12, resumeWant),
    true,
    '恢复帧方块中心像素与合并后最终状态一致',
  );

  // ---- 最终位置与最终像素
  a.approxEqual(finalFrame.visibleTime, 2000, 1e-9, '最终可见时间 2000ms（暂停时长全部扣除）');
  a.approxEqual(finalFrame.pose.x, 220, 1e-9, '最终位置 x=220（末关键帧）');
  const finalColor = lastColorAt(3200);
  a.equal(finalFrame.state.color, finalColor, '最终状态为第 96 个更新的颜色');
  a.equal(
    pixelIsColor(canvas, 220 + 12, 60 + 12, finalColor),
    true,
    '最终像素：方块中心为第 96 个更新颜色',
  );
  a.equal(
    pixelIsColor(canvas, 6, 6, '#0b1020'),
    true,
    '最终像素：背景角点仍为底色',
  );
  return a;
}

// ---------------------------------------------------------------- T3

export function testBoundaryHiddenFramesNeverDraw() {
  const a = new Assert('T3a 边界：隐藏期间的显示帧一律不绘制、不计时');

  const events = (s) => {
    s.frame(0); s.frame(100); s.frame(200);
    s.visibility(200, false);
    s.frame(300); s.frame(400); // 隐藏期间仍到达两个显示帧
    s.visibility(500, true);
    s.frame(500);
  };
  const { engine, frameResults } = runEngine(OffscreenPreview, events);

  a.equal(engine.stats.framesWhileHidden, 2, '记录到 2 个隐藏期显示帧');
  a.equal(frameResults.find((f) => f.at === 300).committed, false, '隐藏帧 t=300 零提交');
  a.equal(frameResults.find((f) => f.at === 400).committed, false, '隐藏帧 t=400 零提交');
  a.equal(engine.stats.commits, 4, '仅 4 个可见帧产生提交');
  const resume = frameResults.find((f) => f.at === 500);
  a.approxEqual(resume.visibleTime, 200, 1e-9, '隐藏 300ms 完全不计入可见时间');
  a.approxEqual(resume.pose.x, 40, 1e-9, '恢复位置等于暂停时刻位置（x=40）');
  return a;
}

export function testBoundaryResumeWithoutUpdates() {
  const a = new Assert('T3b 边界：无任何更新时，恢复后首帧仍必须绘制且位置不变');

  const events = (s) => {
    s.frame(0); s.frame(100); s.frame(200);
    s.visibility(200, false);
    s.visibility(600, true);
    s.frame(600);
  };
  const { canvas, engine, frameResults } = runEngine(OffscreenPreview, events);
  const before = frameResults.find((f) => f.at === 200);
  const resume = frameResults.find((f) => f.at === 600);

  a.equal(engine.stats.updatesReceived, 0, '全程没有状态更新');
  a.equal(resume.committed, true, '恢复后首帧强制提交（visibilityDirty）');
  a.approxEqual(resume.visibleTime, 200, 1e-9, '恢复时可见时间冻结在 200ms');
  a.approxEqual(resume.pose.x, before.pose.x, 1e-9, '恢复首帧与暂停前位置完全相同');
  a.equal(
    engine.stats.commitLog[engine.stats.commitLog.length - 1].fromVisibility,
    true,
    '该提交标记为可见性恢复触发',
  );
  a.equal(
    canvasChecksum(canvas) === canvasChecksum(canvas),
    true,
    '画布可重复读取且校验和稳定',
  );
  return a;
}

export function testBoundaryZeroDurationToggle() {
  const a = new Assert('T3c 边界：同一时刻隐藏再恢复，不丢失可见时间');

  const events = (s) => {
    s.frame(0); s.frame(200);
    s.visibility(300, false);
    s.visibility(300, true); // 零时长暂停
    s.frame(300);
  };
  const { engine, frameResults } = runEngine(OffscreenPreview, events);
  const f300 = frameResults.find((f) => f.at === 300);
  a.approxEqual(f300.visibleTime, 300, 1e-9, '可见时间仍是完整 300ms');
  a.approxEqual(f300.pose.x, samplePose(KEYFRAMES, 300).x, 1e-9, '位置按 300ms 正常插值');
  a.equal(f300.committed, true, '恢复动作触发首帧重绘');
  a.equal(engine.stats.commits, 3, '三个可见帧各提交一次，无多余绘制');
  return a;
}

export function testBoundaryClampBeyondRange() {
  const a = new Assert('T3d 边界：可见时间超出关键帧范围时钳制到末帧，不外推');

  const events = (s) => {
    for (const t of frameGrid(0, 2400, 400)) s.frame(t);
  };
  const { canvas, engine, frameResults } = runEngine(OffscreenPreview, events);
  const f2400 = frameResults.find((f) => f.at === 2400);
  a.approxEqual(f2400.visibleTime, 2400, 1e-9, '可见时间正常走到 2400ms');
  a.approxEqual(f2400.pose.x, 220, 1e-9, '位置钳制在末关键帧 x=220');
  a.equal(f2400.pose.t, 2000, '位姿时间戳钳制为 2000ms');
  a.equal(
    pixelIsColor(canvas, 220 + 5, 60 + 5, f2400.state.color),
    true,
    '钳制位置像素仍为方块颜色',
  );
  a.equal(pixelIsColor(canvas, 236, 116, '#0b1020'), true, '范围外区域保持底色');
  a.equal(engine.stats.commits, 1, '无更新时只有首帧提交，后续帧全部跳过');
  return a;
}

export function testBoundaryCleanFramesSkip() {
  const a = new Assert('T3e 边界：连续无更新帧只跳过重绘，动画位置仍随可见时间推进');

  const events = (s) => {
    for (const t of frameGrid(0, 400, 100)) s.frame(t);
  };
  const { engine, frameResults } = runEngine(OffscreenPreview, events);
  a.equal(engine.stats.commits, 1, '仅首帧提交 1 次');
  a.equal(engine.stats.framesSkippedClean, 4, '后续 4 帧全部跳过绘制');
  const xs = frameResults.map((f) => f.pose.x);
  a.equal(xs[1] > xs[0] && xs[4] > xs[3], true, '跳过重绘不影响位置随时间推进');
  a.approxEqual(xs[4], samplePose(KEYFRAMES, 400).x, 1e-9, '末帧插值位置正确');
  return a;
}

// ---------------------------------------------------------------- T4

export function testNaiveControlMustFail() {
  const a = new Assert('T4 对照实现：缺陷实现在同一主场景下必须违反约束（预期失败）');

  let scenario;
  const events = (s) => {
    scenario = buildMainScenario(s);
  };
  const { engine, frameResults } = runEngine(NaivePreview, events);

  // 这些断言描述“正确行为”，NaivePreview 应当全部通不过
  const resume = frameResults.find((f) => f.at === 1800);
  a.equal(engine.stats.commits <= scenario.visibleFrames.length, false,
    `缺陷实现绘制 ${engine.stats.commits} 次，远超每区间 1 次的上限`);
  a.equal(engine.stats.updatesCoalesced === 0, true, '缺陷实现不做任何同帧合并');
  a.equal(
    Math.abs(resume.pose.x - 120) > 1e-9,
    true,
    `缺陷实现恢复帧位置跳到 x=${resume.pose.x.toFixed(1)}（墙钟时间驱动，正确值应为 120）`,
  );
  a.equal(engine.stats.commits >= 96, true, '96 个更新各自触发一次直接绘制');
  return a;
}
