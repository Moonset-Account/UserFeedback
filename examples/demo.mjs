// 本地合成数据演示：不访问网络、不读取任何真实账户或外部系统。
// 运行：node examples/demo.mjs
//
// 虚构时区表 Example/DST-2026：
//   2026-03-08T07:00Z 春跳 UTC-5 -> UTC-4（跳过当地 02:00-03:00）
//   2026-11-01T06:00Z 秋回 UTC-4 -> UTC-5（重复当地 01:00-02:00）

import { issueCredential, checkAdmission, computeUsableIntervals } from '../index.mjs';

const T = (s) => Date.parse(s);
const line = (s) => console.log(s);

const tzTable = {
  initialOffsetMin: -300,
  transitions: [
    { at: T('2026-03-08T07:00:00Z'), beforeOffsetMin: -300, afterOffsetMin: -240 },
    { at: T('2026-11-01T06:00:00Z'), beforeOffsetMin: -240, afterOffsetMin: -300 },
  ],
};

function showIntervals(title, cred, weekStart) {
  const res = computeUsableIntervals(cred, { weekStart });
  line(`\n== ${title} ==`);
  line(`凭证 ${cred.id}，秋季重复选择=${cred.fallOccurrence}，查询周开始=${weekStart}`);
  for (const iv of res.intervals) {
    const src = iv.sources[0];
    line(
      `  UTC ${iv.startIso} -> ${iv.endIso}  (${iv.durationMinutes} 分钟) ` +
        `依据开始日 ${src.localDate} 周${'一二三四五六日'[src.weekday - 1]} 窗口#${src.windowIndex}`,
    );
  }
  for (const ex of res.excludedInstances) {
    line(`  剔除实例: ${ex.localDate} 窗口#${ex.windowIndex} 原因=${ex.reason}`);
  }
  return res;
}

function showAdmission(cred, at) {
  const r = checkAdmission(cred, at);
  const basis = r.basis
    ? `依据当地日期=${r.basis.localDate}(周${'一二三四五六日'[r.basis.weekday - 1]}) ` +
      `重复序号=${r.basis.occurrence ?? '—'} 当前墙钟=${r.local.date} ${r.local.time}`
    : `当前墙钟=${r.local.date} ${r.local.time}`;
  line(
    `  准入 @${r.atIso} => allowed=${r.allowed} reason=${r.reason} | ${basis}`,
  );
}

// 1) 秋季重复小时的三种签发选择
for (const choice of ['first', 'second', 'both']) {
  const cred = issueCredential({
    id: `demo-fold-${choice}`,
    timezone: tzTable,
    fallOccurrence: choice,
    windows: [{ id: 'fold-hour', weekday: 7, start: '01:00', end: '02:00' }],
  });
  showIntervals(`秋季重复小时窗口 01:00-02:00（${choice}）`, cred, '2026-10-26');
  line('  准入探测:');
  showAdmission(cred, '2026-11-01T05:30:00Z'); // 第一次
  showAdmission(cred, '2026-11-01T06:30:00Z'); // 第二次
}

// 2) 春季跳空
const spring = issueCredential({
  id: 'demo-spring',
  timezone: tzTable,
  windows: [{ id: 'spring-morning', weekday: 7, start: '01:00', end: '04:00' }],
});
showIntervals('春季跳空日窗口 01:00-04:00', spring, '2026-03-02');
line('  准入探测:');
showAdmission(spring, '2026-03-08T06:30:00Z');
showAdmission(spring, '2026-03-08T07:00:00Z');

// 3) 跨午夜 + 节假日开始日规则 + 绝对时间闭馆
const rich = issueCredential({
  id: 'demo-rich',
  timezone: tzTable,
  fallOccurrence: 'both',
  windows: [
    { id: 'fri-night', weekday: 5, start: '22:00', end: '06:00' },
    { id: 'sat-day', weekday: 6, start: '10:00', end: '18:00' },
    { id: 'sun-allday', weekday: 7, start: '00:00', end: '24:00' },
  ],
  holidays: ['2026-10-31'],
  closures: [{ start: '2026-11-01T05:30:00Z', end: '2026-11-01T06:30:00Z', reason: '维护' }],
});
showIntervals('交错周：跨午夜/节假日/闭馆/秋回', rich, '2026-10-26');
line('  准入探测:');
showAdmission(rich, '2026-10-31T03:00:00Z'); // 周五夜跨午夜，依据 10-30
showAdmission(rich, '2026-10-31T14:00:00Z'); // 周六白天遇节假日
showAdmission(rich, '2026-11-01T05:45:00Z'); // 闭馆内
showAdmission(rich, '2026-11-01T05:15:00Z'); // 第一次重复
showAdmission(rich, '2026-11-01T06:45:00Z'); // 第二次重复

line('\n演示完成：以上全部为本地合成数据与离线计算。');
