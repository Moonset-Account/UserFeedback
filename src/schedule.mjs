// 每周本地时间可用时段的规范化与实例展开。
//
// 时段规格（window spec）：
//   {
//     weekday: 1..7,          // 开始日的 ISO 星期：周一=1 ... 周日=7
//     start: '09:00',        // 开始本地挂钟时间（也可用 startMinute 数字）
//     end:   '17:00',        // 结束本地挂钟时间（也可用 endMinute 数字，'24:00' 合法）
//     crossesMidnight?: bool  // 可选；缺省时 end <= start 视为跨到次日
//   }
//
// 跨午夜时段的“归属日”永远是开始日（startDate）：节假日按开始日判断，
// 准入依据的当地日期也是开始日，而不是结束侧的日历日。

import {
  MINUTE_MS,
  parseDateKey,
  parseClockToMinutes,
  formatClockFromMinutes,
  formatWall,
  isoWeekdayOfDateKey,
  toEpochMs,
} from './date-utils.mjs';

export function normalizeWindow(input, index) {
  if (!input || typeof input !== 'object') {
    throw new Error(`windows[${index}] 必须是对象`);
  }

  const weekdayRaw = input.weekday ?? input.isoWeekday ?? input.day;
  const weekday = Number(weekdayRaw);
  if (!Number.isInteger(weekday) || weekday < 1 || weekday > 7) {
    throw new Error(
      `windows[${index}].weekday 必须是 ISO 星期整数 1(周一)..7(周日)，收到 ${String(weekdayRaw)}`,
    );
  }

  let startMinute;
  if (input.startMinute !== undefined && input.startMinute !== null) {
    startMinute = Number(input.startMinute);
  } else if (input.start !== undefined) {
    startMinute = parseClockToMinutes(input.start, `windows[${index}].start`);
  } else {
    throw new Error(`windows[${index}] 缺少 start（'HH:MM'）或 startMinute`);
  }
  if (!Number.isFinite(startMinute) || startMinute < 0 || startMinute > 1439) {
    throw new Error(`windows[${index}].start 必须在 00:00..23:59 之间`);
  }

  let endMinuteOfDay;
  if (input.endMinute !== undefined && input.endMinute !== null) {
    endMinuteOfDay = Number(input.endMinute);
  } else if (input.end !== undefined) {
    endMinuteOfDay = parseClockToMinutes(input.end, `windows[${index}].end`);
  } else {
    throw new Error(`windows[${index}] 缺少 end（'HH:MM'）或 endMinute`);
  }
  if (!Number.isFinite(endMinuteOfDay) || endMinuteOfDay < 0 || endMinuteOfDay > 1440) {
    throw new Error(`windows[${index}].end 必须在 00:00..24:00 之间`);
  }

  let crossesMidnight;
  if (input.crossesMidnight === true) crossesMidnight = true;
  else if (input.crossesMidnight === false) crossesMidnight = false;
  else crossesMidnight = endMinuteOfDay <= startMinute; // 相等按 24 小时处理（00:00-00:00）

  // 跨午夜时把结束分钟平移到次日轴上（例如 06:00 -> 1440+360=1800）。
  const endMinute = crossesMidnight ? endMinuteOfDay + 1440 : endMinuteOfDay;

  return Object.freeze({
    index,
    weekday,
    startMinute,
    endMinute,
    crossesMidnight,
    startLabel: formatClockFromMinutes(startMinute),
    endLabel: formatClockFromMinutes(endMinuteOfDay),
    id: input.id ?? `window-${index + 1}`,
  });
}

export function normalizeWindows(windows) {
  if (!Array.isArray(windows) || windows.length === 0) {
    throw new Error('至少需要一个每周时段 windows');
  }
  return windows.map((w, i) => normalizeWindow(w, i));
}

/**
 * 节假日表：本地日历日期键 'YYYY-MM-DD'（也接受 { date } / { dateKey } 对象）。
 * 返回规范化后的日期键 Set。
 */
export function normalizeHolidays(holidays) {
  const set = new Set();
  for (const [i, h] of (holidays ?? []).entries()) {
    const key = typeof h === 'string'
      ? h
      : (h?.date ?? h?.dateKey ?? h?.key ?? h?.day);
    if (key === undefined || key === null) {
      throw new Error(`holidays[${i}] 必须是 'YYYY-MM-DD' 字符串或 { date: 'YYYY-MM-DD' }`);
    }
    parseDateKey(String(key), `holidays[${i}]`); // 校验真实日历
    set.add(String(key).trim());
  }
  return set;
}

/** 临时闭馆表：绝对 UTC 区间 [{ start, end, reason? }]。 */
export function normalizeClosures(closures) {
  return (closures ?? []).map((c, i) => {
    if (!c || typeof c !== 'object') {
      throw new Error(`closures[${i}] 必须是 { start, end } 对象`);
    }
    const start = toEpochMs(c.start ?? c.from, `closures[${i}].start`);
    const end = toEpochMs(c.end ?? c.to, `closures[${i}].end`);
    if (!(start < end)) {
      throw new Error(`closures[${i}] 的 start 必须严格早于 end（半开区间）`);
    }
    return Object.freeze({
      id: c.id ?? `closure-${i + 1}`,
      start,
      end,
      reason: typeof c.reason === 'string' ? c.reason : 'temporary_closure',
    });
  }).sort((a, b) => a.start - b.start);
}

/**
 * 展开某一个开始日期上的时段实例（不做星期匹配，调用方负责）。
 * 返回朴素墙钟区间 [wallStart, wallEnd) 与归属信息。
 */
export function buildWindowInstance(window, startDateKey) {
  const dayZeroWall = parseDateKey(startDateKey);
  const wallStart = dayZeroWall + window.startMinute * MINUTE_MS;
  const wallEnd = dayZeroWall + window.endMinute * MINUTE_MS;
  const startWall = formatWall(wallStart);
  const endWall = formatWall(wallEnd);
  return {
    windowIndex: window.index,
    windowId: window.id,
    weekday: window.weekday,
    startDate: startDateKey,
    crossesMidnight: window.crossesMidnight || window.endMinute > 1440,
    wallStart,
    wallEnd,
    startWall,
    endWall,
  };
}

/** 某日期键是否与时段的开始日星期匹配。 */
export function dateMatchesWindowWeekday(dateKey, window) {
  return isoWeekdayOfDateKey(dateKey) === window.weekday;
}
