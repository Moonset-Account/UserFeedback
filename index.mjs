// 访客凭证（每周当地时段 + 自定义时区变更表 + 节假日 + 临时闭馆）公开入口。
//
// 用法见 README.md 与 tests/。所有时间区间均为半开 [start, end)，
// 对外输出的绝对时间同时提供 epoch ms 与 ISO-8601 UTC 字符串。

export {
  issueCredential,
  checkAdmission,
  verifyAdmission,
  computeUsableIntervals,
  createTimezone,
  mergeIntervals,
  subtractIntervals,
  parseDateKey,
  parseClockToMinutes,
  dateKeyFromWall,
  addDaysKey,
  isoWeekdayOfDateKey,
  formatWall,
  toIso,
  MINUTE_MS,
  HOUR_MS,
  DAY_MS,
} from './src/credential.mjs';

export { isTimezone } from './src/timezone.mjs';
export {
  normalizeWindow,
  normalizeWindows,
  normalizeHolidays,
  normalizeClosures,
  buildWindowInstance,
} from './src/schedule.mjs';
export {
  mergePieces,
  subtractPieces,
  clipPieces,
  intervalContains,
} from './src/interval.mjs';
