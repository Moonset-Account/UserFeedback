import { describe, test } from 'node:test';
import assert from 'node:assert/strict';
import {
  issueCredential,
  checkAdmission,
  computeUsableIntervals,
} from '../index.mjs';

const MIN = 60_000;
const T = (iso) => Date.parse(iso);
const UTC = (y, mo, d, h = 0, mi = 0) => Date.UTC(y, mo - 1, d, h, mi);

// 合成时区表（虚构数据，离线验证用）：
// 春跳 2026-03-08T07:00Z: -300 -> -240（跳过当地 02:00-03:00）
// 秋回 2026-11-01T06:00Z: -240 -> -300（重复当地 01:00-02:00）
const DST_TZ = {
  initialOffsetMin: -300,
  transitions: [
    { at: T('2026-03-08T07:00:00Z'), beforeOffsetMin: -300, afterOffsetMin: -240 },
    { at: T('2026-11-01T06:00:00Z'), beforeOffsetMin: -240, afterOffsetMin: -300 },
  ],
};
const FALL_T = T('2026-11-01T06:00:00Z');

function tuples(intervals) {
  return intervals.map((i) => [i.start, i.end]);
}

describe('正常场景：固定偏移时区的每周时段签发与准入', () => {
  const cred = issueCredential({
    id: 'cred-fixed-week',
    subject: 'synthetic-visitor-1',
    timezone: { initialOffsetMin: 480 }, // UTC+8，无转换
    windows: [1, 2, 3, 4, 5].map((d) => ({
      id: `weekday-${d}`,
      weekday: d,
      start: '09:00',
      end: '17:00',
    })),
  });

  test('查询周（2026-11-02 周一）给出 5 个正确 UTC 区间', () => {
    const res = computeUsableIntervals(cred, { weekStart: '2026-11-02' });
    assert.equal(res.intervals.length, 5);
    assert.deepEqual(tuples(res.intervals), [
      [T('2026-11-02T01:00:00Z'), T('2026-11-02T09:00:00Z')],
      [T('2026-11-03T01:00:00Z'), T('2026-11-03T09:00:00Z')],
      [T('2026-11-04T01:00:00Z'), T('2026-11-04T09:00:00Z')],
      [T('2026-11-05T01:00:00Z'), T('2026-11-05T09:00:00Z')],
      [T('2026-11-06T01:00:00Z'), T('2026-11-06T09:00:00Z')],
    ]);
    assert.equal(res.intervals[1].localDate, '2026-11-03');
    assert.equal(res.intervals[1].weekday, 2);
    assert.equal(res.intervals[1].durationMinutes, 480);
    // 输出可 JSON 序列化（无函数/循环引用）
    assert.doesNotThrow(() => JSON.stringify(res));
  });

  test('weekStart 可直接传日期字符串；凭证自带 .intervals() 便捷方法', () => {
    const res = cred.intervals('2026-11-02');
    assert.equal(res.intervals.length, 5);
  });

  test('准入在区间内放行，并指出当地日期与星期', () => {
    const ok = checkAdmission(cred, '2026-11-03T02:00:00Z'); // 周二 10:00 UTC+8
    assert.equal(ok.allowed, true);
    assert.equal(ok.reason, 'ok');
    assert.equal(ok.local.date, '2026-11-03');
    assert.equal(ok.local.time, '10:00');
    assert.equal(ok.local.weekday, 2);
    assert.equal(ok.basis.localDate, '2026-11-03');
    assert.equal(ok.basis.weekday, 2);
    assert.equal(ok.basis.occurrence, null);
    assert.equal(ok.repeatedHour, false);
  });

  test('半开边界：起点含、终点不含', () => {
    assert.equal(checkAdmission(cred, '2026-11-03T01:00:00Z').allowed, true);
    const atEnd = checkAdmission(cred, '2026-11-03T09:00:00Z');
    assert.equal(atEnd.allowed, false);
    assert.equal(atEnd.reason, 'outside_weekly_schedule');
  });

  test('周末与周中夜间拒绝', () => {
    const sat = checkAdmission(cred, '2026-11-07T03:00:00Z'); // 周六 11:00
    assert.equal(sat.allowed, false);
    assert.equal(sat.reason, 'outside_weekly_schedule');
    const night = checkAdmission(cred, '2026-11-03T12:00:00Z'); // 周二 20:00
    assert.equal(night.allowed, false);
  });

  test('凭证 .check() 便捷方法与函数式 API 一致', () => {
    assert.equal(cred.check('2026-11-03T02:00:00Z').allowed, true);
  });
});

describe('春季跳空：跳过分钟无使用权', () => {
  const springCred = issueCredential({
    id: 'cred-spring-gap',
    timezone: DST_TZ,
    fallOccurrence: 'both',
    windows: [{ id: 'sun-morning', weekday: 7, start: '01:00', end: '04:00' }],
  });

  test('查询周 2026-03-02 中周日时段映射为两段，总时长扣除跳过的 60 分钟', () => {
    const res = computeUsableIntervals(springCred, { weekStart: '2026-03-02' });
    assert.equal(res.segments.length, 2);
    assert.deepEqual(tuples(res.segments), [
      [T('2026-03-08T06:00:00Z'), T('2026-03-08T07:00:00Z')],
      [T('2026-03-08T07:00:00Z'), T('2026-03-08T08:00:00Z')],
    ]);
    // 两段在 UTC 轴首尾相接，合并为 [06:00,08:00)，但可用时长只有 120 分钟
    assert.equal(res.intervals.length, 1);
    assert.equal(res.intervals[0].durationMinutes, 120);
  });

  test('跳空前后的真实时刻均可准入；转换点瞬间墙钟已跳到 03:00', () => {
    assert.equal(checkAdmission(springCred, '2026-03-08T06:30:00Z').allowed, true);
    const atJump = checkAdmission(springCred, '2026-03-08T07:00:00Z');
    assert.equal(atJump.allowed, true);
    assert.equal(atJump.local.time, '03:00');
    assert.equal(atJump.basis.localDate, '2026-03-08');
    assert.equal(checkAdmission(springCred, '2026-03-08T07:30:00Z').allowed, true);
  });

  test('整个时段都落在跳过区间时，查询周没有任何可用区间', () => {
    const gapOnly = issueCredential({
      id: 'cred-spring-gap-only',
      timezone: DST_TZ,
      windows: [{ weekday: 7, start: '02:00', end: '03:00' }],
    });
    const res = computeUsableIntervals(gapOnly, { weekStart: '2026-03-02' });
    assert.equal(res.intervals.length, 0);
    assert.equal(res.segments.length, 0);
    const admission = checkAdmission(gapOnly, '2026-03-08T07:00:00Z');
    assert.equal(admission.allowed, false);
    assert.equal(admission.reason, 'outside_weekly_schedule');
  });
});

describe('秋季重复小时：签发时选择第一次 / 第二次 / 两次', () => {
  const makeFoldCred = (choice) => issueCredential({
    id: `cred-fold-${choice}`,
    subject: 'fold-visitor',
    timezone: DST_TZ,
    fallOccurrence: choice,
    windows: [{ id: 'fold-hour', weekday: 7, start: '01:00', end: '02:00' }],
  });

  const cases = [
    {
      choice: 'first',
      segments: [[T('2026-11-01T05:00:00Z'), FALL_T]],
      allowedAt: T('2026-11-01T05:30:00Z'),
      deniedFoldAt: T('2026-11-01T06:30:00Z'),
      deniedOccurrence: 2,
      allowedOccurrence: 1,
    },
    {
      choice: 'second',
      segments: [[FALL_T, T('2026-11-01T07:00:00Z')]],
      allowedAt: T('2026-11-01T06:30:00Z'),
      deniedFoldAt: T('2026-11-01T05:30:00Z'),
      deniedOccurrence: 1,
      allowedOccurrence: 2,
    },
    {
      choice: 'both',
      segments: [
        [T('2026-11-01T05:00:00Z'), FALL_T],
        [FALL_T, T('2026-11-01T07:00:00Z')],
      ],
      allowedAt: T('2026-11-01T05:30:00Z'),
      deniedFoldAt: null,
      allowedOccurrence: 1,
    },
  ];

  for (const c of cases) {
    test(`fallOccurrence=${c.choice} 的区间输出`, () => {
      const cred = makeFoldCred(c.choice);
      const res = computeUsableIntervals(cred, { weekStart: '2026-10-26' });
      assert.deepEqual(tuples(res.segments), c.segments);
      if (c.choice === 'both') {
        // 两段相接，合并为覆盖两次重复的 2 小时区间
        assert.equal(res.intervals.length, 1);
        assert.deepEqual(tuples(res.intervals), [[T('2026-11-01T05:00:00Z'), T('2026-11-01T07:00:00Z')]]);
      } else {
        assert.equal(res.intervals.length, 1);
        assert.deepEqual(tuples(res.intervals), c.segments);
      }
    });

    test(`fallOccurrence=${c.choice} 的准入序号判定`, () => {
      const cred = makeFoldCred(c.choice);
      const ok = checkAdmission(cred, c.allowedAt);
      assert.equal(ok.allowed, true, `应放行 ${new Date(c.allowedAt).toISOString()}`);
      assert.equal(ok.basis.localDate, '2026-11-01');
      assert.equal(ok.basis.repeatedHour, true);
      assert.equal(ok.basis.occurrence, c.allowedOccurrence);
      assert.equal(ok.basis.fold.ordinal, c.allowedOccurrence);

      if (c.deniedFoldAt !== null) {
        const denied = checkAdmission(cred, c.deniedFoldAt);
        assert.equal(denied.allowed, false);
        assert.equal(denied.reason, 'fall_occurrence_not_selected');
        assert.equal(denied.basis.occurrence, c.deniedOccurrence);
        assert.equal(denied.basis.selectedFallOccurrence, c.choice);
        assert.equal(denied.basis.localDate, '2026-11-01');
      }
    });
  }

  test('转换点 06:00Z 是第二次起点：first 拒绝、second/both 放行且序号为 2', () => {
    const at = FALL_T;
    assert.equal(checkAdmission(makeFoldCred('first'), at).reason, 'fall_occurrence_not_selected');
    const second = checkAdmission(makeFoldCred('second'), at);
    assert.equal(second.allowed, true);
    assert.equal(second.basis.occurrence, 2);
    const both = checkAdmission(makeFoldCred('both'), at);
    assert.equal(both.allowed, true);
    assert.equal(both.basis.occurrence, 2);
  });

  test('重复小时窗口之外的时刻一律 outside', () => {
    const cred = makeFoldCred('both');
    assert.equal(checkAdmission(cred, T('2026-11-01T04:59:00Z')).reason, 'outside_weekly_schedule');
    assert.equal(checkAdmission(cred, T('2026-11-01T07:00:00Z')).reason, 'outside_weekly_schedule');
  });
});

describe('跨午夜时段：节假日按开始日判断', () => {
  const windows = [
    { id: 'fri-night', weekday: 5, start: '22:00', end: '06:00' }, // 周五开始 -> 周六晨
    { id: 'sat-day', weekday: 6, start: '10:00', end: '18:00' },   // 周六白天
    { id: 'sun-night', weekday: 7, start: '22:00', end: '06:00' }, // 周日开始 -> 周一晨
  ];

  test('节假日为周六 2026-10-31：周五夜时段保留，周六白天剔除', () => {
    const cred = issueCredential({
      id: 'cred-holiday-sat',
      timezone: DST_TZ,
      windows,
      holidays: ['2026-10-31'],
    });
    const res = computeUsableIntervals(cred, { weekStart: '2026-10-26' });

    // 周五 22:00 开始（非节假日），其跨午夜实例完整映射
    assert.deepEqual(tuples(res.intervals).map(([s, e]) => [new Date(s).toISOString(), new Date(e).toISOString()]), [
      ['2026-10-31T02:00:00.000Z', '2026-10-31T10:00:00.000Z'], // fri-night
      ['2026-11-02T03:00:00.000Z', '2026-11-02T11:00:00.000Z'], // sun-night（开始日 11-01 非节假日）
    ]);
    assert.equal(res.excludedInstances.length, 1);
    assert.equal(res.excludedInstances[0].reason, 'holiday');
    assert.equal(res.excludedInstances[0].localDate, '2026-10-31');
    assert.equal(res.excludedInstances[0].windowIndex, 1);

    // 周六凌晨 03:00Z = 周五 23:00 当地：依据日期是开始日周五
    const friLate = checkAdmission(cred, '2026-10-31T03:00:00Z');
    assert.equal(friLate.allowed, true);
    assert.equal(friLate.local.date, '2026-10-30');
    assert.equal(friLate.basis.localDate, '2026-10-30');
    assert.equal(friLate.basis.weekday, 5);
    assert.equal(friLate.basis.crossesMidnight, true);

    // 周六 08:00Z = 周六 04:00 当地，仍在周五开始的跨午夜时段内，依据仍是周五
    const satEarly = checkAdmission(cred, '2026-10-31T08:00:00Z');
    assert.equal(satEarly.allowed, true);
    assert.equal(satEarly.local.date, '2026-10-31');
    assert.equal(satEarly.basis.localDate, '2026-10-30');

    // 周六白天时段因开始日是节假日被拒
    const satDay = checkAdmission(cred, '2026-10-31T14:00:00Z'); // 当地 10:00
    assert.equal(satDay.allowed, false);
    assert.equal(satDay.reason, 'holiday');
    assert.equal(satDay.basis.localDate, '2026-10-31');
    assert.equal(satDay.basis.weekday, 6);

    // 周日夜跨到周一凌晨：依据开始日周日
    const sunNight = checkAdmission(cred, '2026-11-02T05:00:00Z'); // 周一 00:00 当地 (UTC-5)
    assert.equal(sunNight.allowed, true);
    assert.equal(sunNight.local.date, '2026-11-02');
    assert.equal(sunNight.basis.localDate, '2026-11-01');
    assert.equal(sunNight.basis.weekday, 7);
  });

  test('节假日为周日 2026-11-01：周日 22:00 跨午夜时段整体剔除（含周一凌晨）', () => {
    const cred = issueCredential({
      id: 'cred-holiday-sun',
      timezone: DST_TZ,
      windows,
      holidays: ['2026-11-01'],
    });
    const res = computeUsableIntervals(cred, { weekStart: '2026-10-26' });
    assert.ok(!res.intervals.some((i) => i.sources.some((s) => s.localDate === '2026-11-01' && s.windowIndex === 2)));
    const excludedSun = res.excludedInstances.find((e) => e.windowIndex === 2);
    assert.ok(excludedSun);
    assert.equal(excludedSun.localDate, '2026-11-01');

    const mondayEarly = checkAdmission(cred, '2026-11-02T05:00:00Z');
    assert.equal(mondayEarly.allowed, false);
    assert.equal(mondayEarly.reason, 'holiday');
    assert.equal(mondayEarly.basis.localDate, '2026-11-01');
  });

  test('节假日为周一 2026-11-02：不影响周日开始的跨午夜时段（开始日规则）', () => {
    const cred = issueCredential({
      id: 'cred-holiday-mon',
      timezone: DST_TZ,
      windows,
      holidays: ['2026-11-02'],
    });
    const mondayEarly = checkAdmission(cred, '2026-11-02T05:00:00Z');
    assert.equal(mondayEarly.allowed, true);
    assert.equal(mondayEarly.basis.localDate, '2026-11-01');
  });
});

describe('临时闭馆：按绝对时间优先扣除并与秋季转换交错', () => {
  const cred = issueCredential({
    id: 'cred-closure-fold',
    timezone: DST_TZ,
    fallOccurrence: 'both',
    windows: [{ id: 'sun-allday', weekday: 7, start: '00:00', end: '24:00' }],
    closures: [
      {
        id: 'maintenance-fold',
        start: '2026-11-01T05:30:00Z',
        end: '2026-11-01T06:30:00Z',
        reason: '设备维护',
      },
    ],
  });

  test('闭馆区间跨过回拨转换点，把全天可用段切成两段', () => {
    const res = computeUsableIntervals(cred, { weekStart: '2026-10-26' });
    assert.deepEqual(tuples(res.segments), [
      [T('2026-11-01T04:00:00Z'), T('2026-11-01T05:30:00Z')],
      [T('2026-11-01T06:30:00Z'), T('2026-11-02T05:00:00Z')],
    ]);
    assert.equal(res.intervals.length, 2);
    assert.equal(res.closures[0].reason, '设备维护');
  });

  test('闭馆内的时刻优先拒绝；闭馆边界遵循半开约定', () => {
    // 闭馆起点 05:30Z 含
    const atClosureStart = checkAdmission(cred, '2026-11-01T05:30:00Z');
    assert.equal(atClosureStart.allowed, false);
    assert.equal(atClosureStart.reason, 'temporarily_closed');
    assert.equal(atClosureStart.closure.id, 'maintenance-fold');
    // 闭馆中段（同时落在第一次重复小时尾部）
    assert.equal(checkAdmission(cred, '2026-11-01T05:45:00Z').reason, 'temporarily_closed');
    // 转换点 06:00Z 本是第二次重复起点，但闭馆优先
    const atTransition = checkAdmission(cred, FALL_T);
    assert.equal(atTransition.allowed, false);
    assert.equal(atTransition.reason, 'temporarily_closed');
    // 闭馆终点 06:30Z 不含：恢复准入，且属于第二次重复序号 2
    const atClosureEnd = checkAdmission(cred, '2026-11-01T06:30:00Z');
    assert.equal(atClosureEnd.allowed, true);
    assert.equal(atClosureEnd.basis.occurrence, 2);
    // 闭馆前最后可用片段内：第一次重复序号 1
    const before = checkAdmission(cred, '2026-11-01T05:15:00Z');
    assert.equal(before.allowed, true);
    assert.equal(before.basis.occurrence, 1);
    // 闭馆后
    const after = checkAdmission(cred, '2026-11-01T06:45:00Z');
    assert.equal(after.allowed, true);
    assert.equal(after.basis.occurrence, 2);
  });
});

describe('凭证有效期与显式绝对区间查询', () => {
  const cred = issueCredential({
    id: 'cred-validity',
    timezone: { initialOffsetMin: 0 },
    windows: [{ weekday: 7, start: '00:00', end: '24:00' }],
    validFrom: '2026-11-01T00:00:00Z',
    validTo: '2026-11-08T00:00:00Z',
  });

  test('周查询结果与有效期求交', () => {
    const res = computeUsableIntervals(cred, { weekStart: '2026-10-26' });
    assert.deepEqual(tuples(res.intervals), [
      [T('2026-11-01T00:00:00Z'), T('2026-11-02T00:00:00Z')],
    ]);
  });

  test('准入时刻受有效期边界约束', () => {
    assert.equal(checkAdmission(cred, '2026-10-31T23:59:59Z').reason, 'credential_not_yet_valid');
    assert.equal(checkAdmission(cred, '2026-11-01T00:00:00Z').allowed, true);
    const expired = checkAdmission(cred, '2026-11-08T00:00:00Z');
    assert.equal(expired.allowed, false);
    assert.equal(expired.reason, 'credential_expired');
  });

  test('range 查询按绝对 UTC 范围裁剪并自动扩展候选日期', () => {
    const res = computeUsableIntervals(cred, {
      from: '2026-11-01T12:00:00Z',
      to: '2026-11-02T12:00:00Z',
    });
    assert.deepEqual(tuples(res.intervals), [
      [T('2026-11-01T12:00:00Z'), T('2026-11-02T00:00:00Z')],
    ]);
  });
});

describe('重叠时段合并与来源汇总', () => {
  const cred = issueCredential({
    id: 'cred-overlap',
    timezone: { initialOffsetMin: 0 },
    windows: [
      { id: 'w-a', weekday: 7, start: '09:00', end: '12:00' },
      { id: 'w-b', weekday: 7, start: '11:00', end: '14:00' },
    ],
  });

  test('重叠窗口合并为一个区间但保留两个来源', () => {
    const res = computeUsableIntervals(cred, { weekStart: '2026-10-26' });
    assert.equal(res.intervals.length, 1);
    assert.deepEqual(tuples(res.intervals), [[T('2026-11-01T09:00:00Z'), T('2026-11-01T14:00:00Z')]]);
    assert.equal(res.intervals[0].sources.length, 2);
    assert.equal(res.segments.length, 2);
    const hit = checkAdmission(cred, '2026-11-01T11:30:00Z');
    assert.equal(hit.allowed, true);
    assert.equal(hit.basis.windowIndex, 0); // 迭代顺序中的第一个命中
  });
});

describe('完整交错周快照：节假日 + 跨午夜 + 闭馆 + 秋季重复', () => {
  const rich = issueCredential({
    id: 'cred-rich-week',
    subject: 'synthetic-visitor-rich',
    timezone: DST_TZ,
    fallOccurrence: 'both',
    windows: [
      { id: 'mon', weekday: 1, start: '09:00', end: '17:00' },
      { id: 'tue', weekday: 2, start: '09:00', end: '17:00' },
      { id: 'fri-night', weekday: 5, start: '22:00', end: '06:00' },
      { id: 'sat-day', weekday: 6, start: '10:00', end: '18:00' },
      { id: 'sun-allday', weekday: 7, start: '00:00', end: '24:00' },
    ],
    holidays: ['2026-10-31'],
    closures: [
      { id: 'tue-maintenance', start: '2026-10-27T15:00:00Z', end: '2026-10-27T16:00:00Z', reason: '周二维护' },
    ],
  });

  test('查询周全部最终 UTC 区间与原子段符合手工推导', () => {
    const res = computeUsableIntervals(rich, { weekStart: '2026-10-26' });
    assert.deepEqual(tuples(res.intervals), [
      [T('2026-10-26T13:00:00Z'), T('2026-10-26T21:00:00Z')], // 周一 09-17 EDT
      [T('2026-10-27T13:00:00Z'), T('2026-10-27T15:00:00Z')], // 周二被闭馆切前半
      [T('2026-10-27T16:00:00Z'), T('2026-10-27T21:00:00Z')], // 周二后半
      [T('2026-10-31T02:00:00Z'), T('2026-10-31T10:00:00Z')], // 周五夜跨午夜
      [T('2026-11-01T04:00:00Z'), T('2026-11-02T05:00:00Z')], // 周日全天含两次重复（合并）
    ]);
    // 原子段：周二 2 段 + 周日 2 段，其余各 1
    assert.equal(res.segments.length, 6);
    assert.deepEqual(res.excludedInstances.map((e) => e.localDate), ['2026-10-31']);
  });

  test('关键交错时刻的准入结论与依据', () => {
    const probes = [
      { at: '2026-10-26T14:00:00Z', allowed: true, reason: 'ok', date: '2026-10-26', occ: null },
      { at: '2026-10-27T14:30:00Z', allowed: true, reason: 'ok', date: '2026-10-27', occ: null },
      { at: '2026-10-27T15:30:00Z', allowed: false, reason: 'temporarily_closed' },
      { at: '2026-10-27T16:30:00Z', allowed: true, reason: 'ok', date: '2026-10-27', occ: null },
      { at: '2026-10-31T05:00:00Z', allowed: true, reason: 'ok', date: '2026-10-30', occ: null },
      { at: '2026-10-31T14:00:00Z', allowed: false, reason: 'holiday' },
      { at: '2026-11-01T03:59:00Z', allowed: false, reason: 'outside_weekly_schedule' },
      { at: '2026-11-01T04:00:00Z', allowed: true, reason: 'ok', date: '2026-11-01', occ: null },
      { at: '2026-11-01T05:30:00Z', allowed: true, reason: 'ok', date: '2026-11-01', occ: 1 },
      { at: '2026-11-01T06:30:00Z', allowed: true, reason: 'ok', date: '2026-11-01', occ: 2 },
      { at: '2026-11-02T04:59:00Z', allowed: true, reason: 'ok', date: '2026-11-01', occ: null },
      { at: '2026-11-02T05:00:00Z', allowed: false, reason: 'outside_weekly_schedule' },
    ];
    for (const p of probes) {
      const r = checkAdmission(rich, p.at);
      assert.equal(r.allowed, p.allowed, `${p.at} allowed 应为 ${p.allowed}，实际 ${r.reason}`);
      assert.equal(r.reason, p.reason, `${p.at} reason`);
      if (p.allowed) {
        assert.equal(r.basis.localDate, p.date, `${p.at} basis date`);
        assert.equal(r.basis.occurrence, p.occ, `${p.at} occurrence`);
      }
    }
  });
});

describe('输入校验', () => {
  test('缺少 windows / 非法 weekday / 非法时钟 / 非法节假日 / 非法闭馆', () => {
    assert.throws(() => issueCredential({ timezone: DST_TZ }), /至少需要一个每周时段/);
    assert.throws(
      () => issueCredential({ timezone: DST_TZ, windows: [{ weekday: 0, start: '09:00', end: '17:00' }] }),
      /weekday/,
    );
    assert.throws(
      () => issueCredential({ timezone: DST_TZ, windows: [{ weekday: 1, start: '25:00', end: '17:00' }] }),
      /start/,
    );
    assert.throws(
      () => issueCredential({ timezone: DST_TZ, windows: [{ weekday: 1, start: '09:60', end: '17:00' }] }),
      /start/,
    );
    assert.throws(
      () => issueCredential({ timezone: DST_TZ, windows: [{ weekday: 1, start: '09:00', end: '17:00' }], holidays: ['2026-02-31'] }),
      /holidays\[0\]/,
    );
    assert.throws(
      () => issueCredential({
        timezone: DST_TZ,
        windows: [{ weekday: 1, start: '09:00', end: '17:00' }],
        closures: [{ start: '2026-11-01T10:00Z', end: '2026-11-01T09:00Z' }],
      }),
      /closures\[0\]/,
    );
    assert.throws(
      () => issueCredential({
        timezone: DST_TZ,
        windows: [{ weekday: 1, start: '09:00', end: '17:00' }],
        fallOccurrence: 'third',
      }),
      /fallOccurrence/,
    );
    assert.throws(
      () => issueCredential({
        timezone: DST_TZ,
        windows: [{ weekday: 1, start: '09:00', end: '17:00' }],
        validFrom: '2026-11-02T00:00Z',
        validTo: '2026-11-01T00:00Z',
      }),
      /validFrom/,
    );
  });

  test('查询参数与准入参数校验', () => {
    const cred = issueCredential({ timezone: { initialOffsetMin: 0 }, windows: [{ weekday: 1, start: '09:00', end: '17:00' }] });
    assert.throws(() => computeUsableIntervals(cred, {}), /weekStart/);
    assert.throws(() => computeUsableIntervals(cred, { from: '2026-11-01T00:00Z' }), /from.*to/);
    assert.throws(() => computeUsableIntervals(cred, { weekStart: '2026-13-01' }), /weekStart/);
    assert.throws(() => checkAdmission(cred, 'not-a-time'), /at/);
    assert.throws(() => checkAdmission({ kind: 'nope' }, T('2026-11-03T10:00Z')), /issueCredential/);
  });
});
