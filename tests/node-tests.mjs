/**
 * Node 侧纯逻辑测试（不依赖 Web Audio）：段模型与调度计划。
 * 运行：node tests/node-tests.mjs
 * 真实音频渲染断言在浏览器测试（tests/browser-tests.js + tests/index.html）。
 */

'use strict';

import assert from 'node:assert/strict';
import {
  normalizeSegments,
  expectedGainAt,
  totalFrames,
  boundaryFrames,
} from '../src/segments.js';
import { planEnvelope, countEvents } from '../src/scheduler.js';
import {
  scenarioA182,
  scenarioB195,
  scenarioCHolds,
  scenarioDAllLinear,
  scenarioEEdge,
  MONO_EVENT_BUDGET,
  MAX_AMPLITUDE_ERROR,
  SAMPLE_RATES,
} from '../src/scenarios.js';

let passed = 0;
function test(name, fn) {
  fn();
  passed++;
  console.log(`PASS  ${name}`);
}

// ---- 段模型归一化与校验 ----------------------------------------------------
test('normalizeSegments: 自动补 start 且段必须首尾相接', () => {
  const segs = normalizeSegments([
    { frames: 3, type: 'hold', value0: 0.5 },
    { frames: 2, type: 'linear', value0: 0.5, value1: 1 },
  ]);
  assert.equal(segs[0].start, 0);
  assert.equal(segs[1].start, 3);
  assert.equal(totalFrames(segs), 5);
  assert.throws(() => normalizeSegments([{ frames: 0, type: 'hold', value0: 1 }]));
  assert.throws(() => normalizeSegments([{ frames: 1, type: 'bogus', value0: 1 }]));
  assert.throws(() =>
    normalizeSegments([
      { frames: 1, type: 'hold', value0: 1 },
      { start: 5, frames: 1, type: 'hold', value0: 1 },
    ])
  );
});

test('hold 段 value1 归一为 value0；1帧线性段退化为恒定点', () => {
  const segs = normalizeSegments([
    { frames: 2, type: 'hold', value0: 0.3 },
    { frames: 1, type: 'linear', value0: 0.7, value1: 0.9 },
  ]);
  assert.equal(segs[0].value1, 0.3);
  assert.equal(expectedGainAt(segs, 2), 0.7);
});

// ---- 参考模型手算值 --------------------------------------------------------
test('expectedGainAt: 线性插值、恒定保持、瞬间跳变', () => {
  const segs = normalizeSegments([
    { frames: 3, type: 'linear', value0: 0.0, value1: 1.0 }, // 帧0,1,2
    { frames: 2, type: 'hold', value0: 0.4 }, // 帧3,4（跳变 1.0 -> 0.4）
  ]);
  assert.equal(expectedGainAt(segs, 0), 0.0);
  assert.equal(expectedGainAt(segs, 1), 0.5);
  assert.equal(expectedGainAt(segs, 2), 1.0); // 段尾命中
  assert.equal(expectedGainAt(segs, 3), 0.4); // 跳变后首帧命中新值
  assert.equal(expectedGainAt(segs, 4), 0.4);
  assert.throws(() => expectedGainAt(segs, 5));
});

test('expectedGainAt: 2 点短斜坡两端精确命中原标记', () => {
  const segs = normalizeSegments([
    { frames: 32, type: 'linear', value0: 0.2, value1: 0.8 },
    { frames: 2, type: 'linear', value0: 0.9, value1: 0.3 },
  ]);
  assert.equal(expectedGainAt(segs, 32), 0.9); // 短段首帧
  assert.equal(expectedGainAt(segs, 33), 0.3); // 短段尾帧
});

test('boundaryFrames: 返回每段首帧帧号', () => {
  const a = normalizeSegments(scenarioA182().segments);
  assert.deepEqual(boundaryFrames(a), [0, 32, 34, 74, 76, 104, 148, 164]);
});

// ---- 场景结构符合题面 ------------------------------------------------------
test('场景 A/B/C/D/E 均为 8 段；A/C/D/E=182帧，B=195帧', () => {
  for (const f of [scenarioA182, scenarioCHolds, scenarioDAllLinear, scenarioEEdge]) {
    const s = f();
    assert.equal(normalizeSegments(s.segments).length, 8);
    assert.equal(totalFrames(s.segments), 182);
  }
  const b = scenarioB195();
  assert.equal(normalizeSegments(b.segments).length, 8);
  assert.equal(b.segments[0].frames, 45); // 长段延长到 45
  assert.equal(totalFrames(b.segments), 195);
});

test('场景 A 含 32 点长段与两个 2 点短段', () => {
  const lengths = scenarioA182().segments.map((s) => s.frames);
  assert.equal(lengths[0], 32);
  assert.deepEqual(
    lengths.filter((n) => n === 2),
    [2, 2]
  );
});

// ---- compact 调度计划：结构与事件数 ---------------------------------------
test('compact: 8 段最坏 16 事件，全部场景/采样率 <= 24 预算', () => {
  for (const rate of SAMPLE_RATES) {
    for (const f of [scenarioA182, scenarioB195, scenarioCHolds, scenarioDAllLinear, scenarioEEdge]) {
      const s = f();
      const plan = planEnvelope(s.segments, rate, 'compact');
      assert.ok(countEvents(plan) <= MONO_EVENT_BUDGET,
        `${s.name}@${rate} 事件数 ${countEvents(plan)} 超预算`);
      // 结构：每段 1 个 setValueAtTime，线性且 frames>1 再加 1 个 ramp
      const setCount = plan.events.filter((e) => e.method === 'setValueAtTime').length;
      const rampCount = plan.events.filter((e) => e.method === 'linearRampToValueAtTime').length;
      assert.equal(setCount, 8);
      const expectedRamps = s.segments.filter((x) => x.type === 'linear' && x.frames > 1).length;
      assert.equal(rampCount, expectedRamps);
    }
  }
});

test('compact: 事件时间以帧号/采样率表达，44.1k 与 48k 不同', () => {
  const seg = scenarioA182().segments;
  const p44 = planEnvelope(seg, 44100, 'compact');
  const p48 = planEnvelope(seg, 48000, 'compact');
  assert.equal(p44.events[0].time, 0);
  assert.equal(p44.events[1].time, 31 / 44100); // 第一段尾帧
  assert.equal(p48.events[1].time, 31 / 48000);
});

test('compact: 段间跳变由相邻 setValueAtTime 不同值表达', () => {
  const plan = planEnvelope(scenarioA182().segments, 48000, 'compact');
  const sets = plan.events.filter((e) => e.method === 'setValueAtTime');
  assert.equal(sets[1].value, 0.5); // 第二段首值，与上段尾值 0.8 构成跳变
  assert.equal(sets[3].value, 0.9); // 第四段首值，与上段尾值 0.1 构成跳变
});

// ---- naive 症状复现 --------------------------------------------------------
test('naive: 182 帧样本 = 每声道 182 个事件（复现题面症状）', () => {
  const s = scenarioA182();
  const plan = planEnvelope(s.segments, 44100, 'naive');
  assert.equal(countEvents(plan), 182);
  assert.ok(countEvents(plan) > MONO_EVENT_BUDGET);
  // 逐点事件的值与参考模型一致（所以“听起来正确”）
  for (const frame of [0, 31, 32, 33, 74, 75, 181]) {
    const ev = plan.events[frame];
    assert.equal(ev.time, frame / 44100);
    assert.ok(Math.abs(ev.value - expectedGainAt(s.segments, frame)) <= Number.EPSILON);
  }
});

test('naive: 195 帧（45 点长段）= 195 个事件，仍超预算', () => {
  const s = scenarioB195();
  assert.equal(countEvents(planEnvelope(s.segments, 48000, 'naive')), 195);
});

test('容差常量为题目要求的 0.0001', () => {
  assert.equal(MAX_AMPLITUDE_ERROR, 0.0001);
});

console.log(`\nNode 纯逻辑测试全部通过：${passed} 个测试`);
