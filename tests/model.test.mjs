/**
 * 纯逻辑测试：node --test tests/model.test.mjs
 * 覆盖公开样例、半开区间边界矩阵、同刻交接语义、每轨状态恢复、几何阈值与波形确定性。
 */
import test from 'node:test';
import assert from 'node:assert/strict';

import { SAMPLE_INPUT } from '../src/sample-input.js';
import {
  isActiveAt,
  coverageAt,
  activeIntervals,
  boundaryAt,
  clampTime,
  timeToX,
  xToTime,
  isYStable,
  formatTime,
} from '../src/model.js';
import { createTrackStore } from '../src/state.js';
import { mulberry32, generateSegmentSamples, buildWaveformPackets } from '../src/waveform.js';

const [TRACK_A, TRACK_B] = SAMPLE_INPUT.tracks;

test('公开样例输入与题面完全一致：A=64 B=96，每轨 [0,4)[2,5)[4,7)', () => {
  assert.equal(SAMPLE_INPUT.duration, 7);
  assert.equal(TRACK_A.id, 'A');
  assert.equal(TRACK_A.publicHeight, 64);
  assert.equal(TRACK_B.id, 'B');
  assert.equal(TRACK_B.publicHeight, 96);
  for (const track of [TRACK_A, TRACK_B]) {
    assert.deepEqual(
      track.intervals.map((i) => [i.start, i.end]),
      [[0, 4], [2, 5], [4, 7]],
    );
  }
  // 两轨同名区间（题面“换轨常有同名区间”场景）
  assert.deepEqual(
    TRACK_A.intervals.map((i) => i.name),
    TRACK_B.intervals.map((i) => i.name),
  );
});

test('半开区间 [start,end)：开始时刻计入，结束时刻不计', () => {
  const iv = TRACK_A.intervals[0]; // [0,4)
  assert.equal(isActiveAt(iv, 0), true);   // 起点算
  assert.equal(isActiveAt(iv, 3.999), true);
  assert.equal(isActiveAt(iv, 4), false);  // 终点不算
  assert.equal(isActiveAt(iv, 4.0001), false);
  assert.equal(isActiveAt(iv, -1), false);
  assert.equal(isActiveAt(iv, NaN), false);
});

test('覆盖数边界矩阵（正常 + 边界条件）', () => {
  const expected = {
    0: 1,
    1: 1,
    2: 2,   // [0,4) 与 [2,5)
    3: 2,
    3.5: 2,
    3.999999: 2,
    4: 2,   // 关键样例：[0,4) 退出，[4,7) 进入，[2,5) 仍在
    4.000001: 2,
    5: 1,   // [2,5) 结束
    6: 1,
    6.999999: 1,
    7: 0,   // [4,7) 结束，全空
  };
  for (const [t, want] of Object.entries(expected)) {
    for (const track of [TRACK_A, TRACK_B]) {
      assert.equal(
        coverageAt(track.intervals, Number(t)),
        want,
        `轨${track.id} t=${t} 期望覆盖 ${want}`,
      );
    }
  }
  // 样例可观察结果
  assert.equal(coverageAt(TRACK_A.intervals, 4), 2);
  assert.equal(coverageAt(TRACK_B.intervals, 4), 2);
});

test('t=4 同刻结束/开始只保留当刻仍有效的区间', () => {
  const b = boundaryAt(TRACK_A.intervals, 4);
  assert.deepEqual(b.ending.map((i) => i.id), ['A-i1']);
  assert.deepEqual(b.starting.map((i) => i.id), ['A-i3']);
  assert.deepEqual(b.active.map((i) => i.id), ['A-i2', 'A-i3']);
  assert.deepEqual(activeIntervals(TRACK_A.intervals, 4).map((i) => i.name), ['中段', '尾段']);

  const b0 = boundaryAt(TRACK_A.intervals, 0);
  assert.equal(b0.ending.length, 0);
  assert.deepEqual(b0.starting.map((i) => i.id), ['A-i1']);

  const b7 = boundaryAt(TRACK_A.intervals, 7);
  assert.deepEqual(b7.ending.map((i) => i.id), ['A-i3']);
  assert.equal(b7.active.length, 0);
});

test('时间钳制与秒/像素换算', () => {
  assert.equal(clampTime(-3, 7), 0);
  assert.equal(clampTime(99, 7), 7);
  assert.equal(clampTime(4, 7), 4);
  assert.equal(timeToX(4, 150), 600);
  assert.equal(xToTime(600, 150, 7), 4);
  assert.equal(xToTime(9999, 150, 7), 7);
  assert.equal(formatTime(4), '4.00');
  assert.equal(formatTime(3.1), '3.10');
});

test('几何稳定性阈值：|ΔY| ≤ 1px 才通过', () => {
  assert.equal(isYStable(212.0, 212.0), true);
  assert.equal(isYStable(212.0, 212.99), true);
  assert.equal(isYStable(212.0, 213.0), true);
  assert.equal(isYStable(212.0, 213.01), false);
  assert.equal(isYStable(212.0, 164.0), false); // 旧布局推挤 48px
  assert.equal(isYStable(NaN, 212), false);
});

test('每轨视图状态：离开再回来恢复选中位置与覆盖数', () => {
  const store = createTrackStore(SAMPLE_INPUT.tracks, {
    duration: 7, initialTime: 4, initialTrackId: 'A',
  });
  assert.equal(store.activeTrackId, 'A');
  assert.equal(store.coverageForTrack('A'), 2);

  // 在 A 上设置 t=0 并选中 A-i1
  store.setTime(0, 'A');
  store.selectInterval('A', 'A-i1');
  assert.equal(store.coverageForTrack('A'), 1);

  // 切到 B，设置不同状态
  store.selectTrack('B');
  assert.equal(store.activeTrackId, 'B');
  assert.deepEqual(store.getState('A'), {
    trackId: 'A', selectedIntervalId: 'A-i1', time: 0,
  }); // A 的状态未被切换破坏
  store.setTime(5, 'B');
  store.selectInterval('B', 'B-i3');
  assert.equal(store.coverageForTrack('B'), 1);

  // 回到 A：完整恢复
  store.selectTrack('A');
  const viewA = store.activeView();
  assert.equal(viewA.state.selectedIntervalId, 'A-i1');
  assert.equal(viewA.state.time, 0);
  assert.equal(viewA.coverage, 1);
  assert.equal(viewA.selected.id, 'A-i1');

  // 再回 B
  store.selectTrack('B');
  const viewB = store.activeView();
  assert.equal(viewB.state.selectedIntervalId, 'B-i3');
  assert.equal(viewB.state.time, 5);
  assert.equal(viewB.coverage, 1);

  // 非法轨道/区间应抛错，而不是静默串状态
  assert.throws(() => store.selectTrack('C'), /未知轨道/);
  assert.throws(() => store.selectInterval('A', 'NOT-EXIST'), /不存在区间/);
});

test('reset 恢复到默认检视状态', () => {
  const store = createTrackStore(SAMPLE_INPUT.tracks, { initialTime: 4 });
  store.setTime(0, 'A');
  store.selectInterval('A', 'A-i2');
  store.selectTrack('B');
  store.setTime(2, 'B');
  store.reset();
  assert.equal(store.activeTrackId, 'A');
  assert.equal(store.getState('A').time, 4);
  assert.equal(store.getState('A').selectedIntervalId, null);
  assert.equal(store.getState('B').time, 4);
  assert.equal(store.coverageForTrack('A'), 2);
});

test('状态订阅在切换/修改时收到快照', () => {
  const store = createTrackStore(SAMPLE_INPUT.tracks);
  const events = [];
  const unsub = store.subscribe((snap, reason) => events.push(reason));
  store.selectTrack('B');
  store.setTime(1);
  store.selectInterval('B', 'B-i1');
  assert.deepEqual(events, ['select-track', 'set-time', 'select-interval']);
  unsub();
  store.setTime(6);
  assert.equal(events.length, 3);
});

test('波形样本确定性：同种子同结果，不同种子不同', () => {
  const r1 = mulberry32(12345);
  const r2 = mulberry32(12345);
  const a = Array.from({ length: 32 }, () => r1());
  const b = Array.from({ length: 32 }, () => r2());
  assert.deepEqual(a, b);
  const r3 = mulberry32(999);
  assert.notDeepEqual(a, Array.from({ length: 32 }, () => r3()));

  const s1 = generateSegmentSamples(TRACK_A.intervals[0], 'A', 128);
  const s2 = generateSegmentSamples(TRACK_A.intervals[0], 'A', 128);
  assert.equal(s1.length, 128);
  assert.ok(s1.every((v) => v >= -1 && v <= 1));
  assert.ok(s1.some((v) => v !== 0));
  // Float32Array 深比较
  assert.ok(s1.every((v, i) => v === s2[i]));
});

test('波形包按区间生成且延迟为正、A 首包刻意最晚', () => {
  const packetsA = buildWaveformPackets(TRACK_A);
  const packetsB = buildWaveformPackets(TRACK_B);
  assert.equal(packetsA.length, 3);
  assert.equal(packetsB.length, 3);
  for (const p of [...packetsA, ...packetsB]) {
    assert.ok(p.delayMs > 0);
    assert.equal(p.samples.length, 180);
    const track = p.trackId === 'A' ? TRACK_A : TRACK_B;
    const iv = track.intervals.find((x) => x.id === p.intervalId);
    assert.ok(iv, `包 ${p.intervalId} 应能找到对应区间`);
    assert.equal(p.start, iv.start);
    assert.equal(p.end, iv.end);
  }
  // A 的第一个包（迟到波形叙事）晚于 B 的第一个包
  assert.ok(packetsA[0].delayMs > packetsB[0].delayMs);
  // 每个包的 intervalId 与轨道前缀一致，避免同名区间混淆
  assert.deepEqual(packetsA.map((p) => p.intervalId), ['A-i1', 'A-i2', 'A-i3']);
  assert.deepEqual(packetsB.map((p) => p.intervalId), ['B-i1', 'B-i2', 'B-i3']);
});
