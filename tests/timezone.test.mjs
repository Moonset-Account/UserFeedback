import { describe, test } from 'node:test';
import assert from 'node:assert/strict';
import { createTimezone } from '../index.mjs';

const MIN = 60_000;
const UTC = (y, mo, d, h = 0, mi = 0) => Date.UTC(y, mo - 1, d, h, mi);

// 合成的“北美式”变更表（数据完全虚构，仅用于本地验证）：
// 2026-03-08T07:00Z 春跳 -300 -> -240（跳过当地 02:00-03:00）
// 2026-11-01T06:00Z 秋回 -240 -> -300（重复当地 01:00-02:00）
const SPRING_T = UTC(2026, 3, 8, 7, 0);
const FALL_T = UTC(2026, 11, 1, 6, 0);

function dstTz(extra = {}) {
  return createTimezone({
    initialOffsetMin: -300,
    transitions: [
      { at: SPRING_T, beforeOffsetMin: -300, afterOffsetMin: -240 },
      { at: FALL_T, beforeOffsetMin: -240, afterOffsetMin: -300 },
    ],
    ...extra,
  });
}

describe('时区变更表基础行为', () => {
  test('无转换表的固定偏移时区', () => {
    const tz = createTimezone({ initialOffsetMin: 480 });
    assert.equal(tz.offsetAt(UTC(2026, 11, 3, 12, 0)), 480);
    // 本地 09:00-17:00 (UTC+8) => UTC 01:00-09:00
    const segs = tz.mapWallInterval(UTC(2026, 11, 3, 9, 0), UTC(2026, 11, 3, 17, 0));
    assert.deepEqual(segs.map((s) => [s.start, s.end]), [
      [UTC(2026, 11, 3, 1, 0), UTC(2026, 11, 3, 9, 0)],
    ]);
  });

  test('调用方乱序传入转换点时自动按 UTC 时间排序', () => {
    const tz = createTimezone({
      initialOffsetMin: -300,
      transitions: [
        { at: FALL_T, beforeOffsetMin: -240, afterOffsetMin: -300 },
        { at: SPRING_T, beforeOffsetMin: -300, afterOffsetMin: -240 },
      ],
    });
    assert.equal(tz.transitions[0].at, SPRING_T);
    assert.equal(tz.transitions[1].at, FALL_T);
  });

  test('offsetAt 在转换点采用 after 偏移（半开约定）', () => {
    const tz = dstTz();
    assert.equal(tz.offsetAt(SPRING_T - 1), -300);
    assert.equal(tz.offsetAt(SPRING_T), -240); // 转换点瞬间起新偏移
    assert.equal(tz.offsetAt(SPRING_T + 1), -240);
    assert.equal(tz.offsetAt(FALL_T - 1), -240);
    assert.equal(tz.offsetAt(FALL_T), -300);
    assert.equal(tz.offsetAt(FALL_T + 1), -300);
    assert.equal(tz.offsetAt(UTC(2027, 1, 1)), -300);
  });

  test('非法偏移与坏时间被拒绝', () => {
    assert.throws(() => createTimezone({ transitions: [{ at: FALL_T, beforeOffsetMin: 'x', afterOffsetMin: -300 }] }));
    const tz = dstTz();
    assert.throws(() => tz.mapWallInterval(10, 5));
    assert.throws(() => tz.mapWallInterval(10, 20, { fallOccurrence: 'maybe' }));
    assert.throws(() => tz.describeAt('not-a-date'));
  });
});

describe('春季前跳：跳过的分钟没有使用权', () => {
  const tz = dstTz();

  test('跨越跳空的 01:00-04:00 被拆成两个真实 UTC 段，跳过 60 分钟', () => {
    const segs = tz.mapWallInterval(UTC(2026, 3, 8, 1, 0), UTC(2026, 3, 8, 4, 0));
    assert.deepEqual(segs.map((s) => [s.start, s.end]), [
      [UTC(2026, 3, 8, 6, 0), UTC(2026, 3, 8, 7, 0)], // 本地 01:00-02:00 (EST)
      [UTC(2026, 3, 8, 7, 0), UTC(2026, 3, 8, 8, 0)], // 本地 03:00-04:00 (EDT)
    ]);
    const totalMinutes = segs.reduce((acc, s) => acc + (s.end - s.start) / MIN, 0);
    assert.equal(totalMinutes, 120); // 名义 180 - 跳过 60
  });

  test('完全落在跳空 [02:00,03:00) 的时段不产生任何 UTC 段', () => {
    const segs = tz.mapWallInterval(UTC(2026, 3, 8, 2, 0), UTC(2026, 3, 8, 3, 0));
    assert.deepEqual(segs, []);
  });

  test('跳空两侧的墙钟映射在转换点处直接跃迁（不存在 02:30 对应的 UTC）', () => {
    const before = tz.describeAt(UTC(2026, 3, 8, 6, 59));
    const at = tz.describeAt(SPRING_T);
    assert.equal(before.local.time, '01:59');
    assert.equal(before.offsetMin, -300);
    assert.equal(at.local.time, '03:00');
    assert.equal(at.offsetMin, -240);
    assert.equal(at.repeatedHour, false);
  });
});

describe('秋季回拨：重复小时的第一次/第二次/两次', () => {
  const tz = dstTz();
  const foldStartWall = UTC(2026, 11, 1, 1, 0); // 重复墙钟小时 01:00
  const foldEndWall = UTC(2026, 11, 1, 2, 0);   // 02:00

  test("fallOccurrence='first' 只保留早一次 [05:00Z,06:00Z)", () => {
    const segs = tz.mapWallInterval(foldStartWall, foldEndWall, { fallOccurrence: 'first' });
    assert.deepEqual(segs.map((s) => [s.start, s.end]), [
      [UTC(2026, 11, 1, 5, 0), FALL_T],
    ]);
  });

  test("fallOccurrence='second' 只保留晚一次 [06:00Z,07:00Z)", () => {
    const segs = tz.mapWallInterval(foldStartWall, foldEndWall, { fallOccurrence: 'second' });
    assert.deepEqual(segs.map((s) => [s.start, s.end]), [
      [FALL_T, UTC(2026, 11, 1, 7, 0)],
    ]);
  });

  test("fallOccurrence='both' 保留两段且互不重叠", () => {
    const segs = tz.mapWallInterval(foldStartWall, foldEndWall, { fallOccurrence: 'both' });
    assert.deepEqual(segs.map((s) => [s.start, s.end]), [
      [UTC(2026, 11, 1, 5, 0), FALL_T],
      [FALL_T, UTC(2026, 11, 1, 7, 0)],
    ]);
  });

  test('宽窗口 00:00-03:00 按选择修剪重复部分且保留普通小时', () => {
    const wideStart = UTC(2026, 11, 1, 0, 0);
    const wideEnd = UTC(2026, 11, 1, 3, 0);

    const first = tz.mapWallInterval(wideStart, wideEnd, { fallOccurrence: 'first' });
    assert.deepEqual(first.map((s) => [s.start, s.end]), [
      [UTC(2026, 11, 1, 4, 0), FALL_T], // 本地 00:00-02:00（含第一次重复）
      [UTC(2026, 11, 1, 7, 0), UTC(2026, 11, 1, 8, 0)], // 本地 02:00-03:00
    ]);

    const second = tz.mapWallInterval(wideStart, wideEnd, { fallOccurrence: 'second' });
    assert.deepEqual(second.map((s) => [s.start, s.end]), [
      [UTC(2026, 11, 1, 4, 0), UTC(2026, 11, 1, 5, 0)], // 本地 00:00-01:00
      [FALL_T, UTC(2026, 11, 1, 8, 0)], // 本地 01:00-03:00（含第二次重复）
    ]);
  });

  test('describeAt 指出当地日期与重复小时序号，边界遵循半开约定', () => {
    const first = tz.describeAt(UTC(2026, 11, 1, 5, 30));
    assert.equal(first.local.date, '2026-11-01');
    assert.equal(first.local.time, '01:30');
    assert.equal(first.repeatedHour, true);
    assert.equal(first.occurrence, 1);
    assert.equal(first.fold.ordinal, 1);

    const second = tz.describeAt(UTC(2026, 11, 1, 6, 30));
    assert.equal(second.repeatedHour, true);
    assert.equal(second.occurrence, 2);

    const atTransition = tz.describeAt(FALL_T); // 06:00Z 正好是第二次起点
    assert.equal(atTransition.local.time, '01:00');
    assert.equal(atTransition.occurrence, 2);

    const afterFold = tz.describeAt(UTC(2026, 11, 1, 7, 0)); // 第二次终点
    assert.equal(afterFold.local.time, '02:00');
    assert.equal(afterFold.repeatedHour, false);
    assert.equal(afterFold.occurrence, null);
  });

  test('支持非 60 分钟的任意偏移切换（30 分钟回拨）', () => {
    const tz30 = createTimezone({
      initialOffsetMin: 60,
      transitions: [
        { at: UTC(2026, 5, 10, 1, 0), beforeOffsetMin: 60, afterOffsetMin: 30 },
      ],
    });
    const t = UTC(2026, 5, 10, 1, 0);
    // 重复墙钟区间 [01:30, 02:00)（长度 30 分钟）
    const overlapStartWall = UTC(2026, 5, 10, 1, 30);
    const overlapEndWall = UTC(2026, 5, 10, 2, 0);
    const first = tz30.mapWallInterval(overlapStartWall, overlapEndWall, { fallOccurrence: 'first' });
    const second = tz30.mapWallInterval(overlapStartWall, overlapEndWall, { fallOccurrence: 'second' });
    assert.deepEqual(first.map((s) => [s.start, s.end]), [[t - 30 * MIN, t]]);
    assert.deepEqual(second.map((s) => [s.start, s.end]), [[t, t + 30 * MIN]]);
    assert.equal(tz30.describeAt(t - 15 * MIN).occurrence, 1);
    assert.equal(tz30.describeAt(t + 15 * MIN).occurrence, 2);
  });
});
