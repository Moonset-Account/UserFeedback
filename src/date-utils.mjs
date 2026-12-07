// 基础时间常量与“本地挂钟时间”工具。
//
// 设计约定：时区表里的偏移量 offsetMin = 当地时间 - UTC（分钟），
// 例如 UTC+8 为 480，UTC-5 为 -300。
//
// 为了让合成测试与机器时区无关，所有“本地日历字段”都存成一个朴素毫秒数
// wallMs = Date.UTC(y, m-1, d, H, M, ...)，即直接用 UTC 分量承载挂钟字段；
// 真正的绝对时刻（epoch ms）与 wallMs 之间通过 offsetMin 换算：
//     wallMs = utcMs + offsetMin * 60000
//     utcMs  = wallMs - offsetMin * 60000
//
// 所有区间一律采用半开区间 [start, end)：起点可用，终点不可用。

export const MINUTE_MS = 60_000;
export const HOUR_MS = 60 * MINUTE_MS;
export const DAY_MS = 24 * HOUR_MS;

/** 把 number(epoch ms) / Date / ISO 字符串统一成 epoch ms。 */
export function toEpochMs(value, field = 'time') {
  if (value === null || value === undefined) {
    throw new Error(`${field} 不能为空`);
  }
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) throw new Error(`${field} 不是有效时间: ${String(value)}`);
    return value;
  }
  if (value instanceof Date) {
    const ms = value.getTime();
    if (Number.isNaN(ms)) throw new Error(`${field} 是无效 Date`);
    return ms;
  }
  if (typeof value === 'string') {
    const ms = Date.parse(value);
    if (Number.isNaN(ms)) throw new Error(`${field} 不是可解析的时间: ${JSON.stringify(value)}`);
    return ms;
  }
  throw new Error(`${field} 的类型不受支持: ${typeof value}`);
}

export function pad2(n) {
  return String(n).padStart(2, '0');
}

/**
 * 解析本地日历日期键 'YYYY-MM-DD'，返回该日 00:00 的朴素 wallMs。
 * 同时校验真实日历（拒绝 2026-02-31 之类）。
 */
export function parseDateKey(key, field = 'date') {
  if (typeof key !== 'string') {
    throw new Error(`${field} 必须是 'YYYY-MM-DD' 字符串，收到 ${String(key)}`);
  }
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(key.trim());
  if (!m) throw new Error(`${field} 格式应为 YYYY-MM-DD: ${JSON.stringify(key)}`);
  const y = Number(m[1]);
  const mo = Number(m[2]);
  const d = Number(m[3]);
  if (mo < 1 || mo > 12 || d < 1 || d > 31) {
    throw new Error(`${field} 月份/日期越界: ${key}`);
  }
  const ms = Date.UTC(y, mo - 1, d);
  const dt = new Date(ms);
  if (
    dt.getUTCFullYear() !== y ||
    dt.getUTCMonth() !== mo - 1 ||
    dt.getUTCDate() !== d
  ) {
    throw new Error(`${field} 不是真实日历日期: ${key}`);
  }
  return ms;
}

/** 由朴素 wallMs 取本地日期键 'YYYY-MM-DD'。 */
export function dateKeyFromWall(wallMs) {
  const d = new Date(wallMs);
  return `${d.getUTCFullYear()}-${pad2(d.getUTCMonth() + 1)}-${pad2(d.getUTCDate())}`;
}

/** 日期键加减天数，返回新的日期键。 */
export function addDaysKey(key, days) {
  return dateKeyFromWall(parseDateKey(key) + days * DAY_MS);
}

/** 由朴素 wallMs 求 ISO 星期：周一=1 ... 周日=7。 */
export function isoWeekdayOfWall(wallMs) {
  return (new Date(wallMs).getUTCDay() + 6) % 7 + 1;
}

export function isoWeekdayOfDateKey(key) {
  return isoWeekdayOfWall(parseDateKey(key));
}

/**
 * 解析 'HH:MM' 时钟为当日分钟数。允许 '24:00'（=1440，表示当日结束）。
 * 也接受已经是分钟数的 number。
 */
export function parseClockToMinutes(value, field = 'clock') {
  if (typeof value === 'number') {
    if (!Number.isFinite(value) || value < 0 || value > 1440) {
      throw new Error(`${field} 分钟数应在 0..1440 之间: ${value}`);
    }
    return value;
  }
  if (typeof value !== 'string') {
    throw new Error(`${field} 必须是 'HH:MM' 字符串或分钟数`);
  }
  const m = /^(\d{1,2}):(\d{2})$/.exec(value.trim());
  if (!m) throw new Error(`${field} 格式应为 'HH:MM': ${JSON.stringify(value)}`);
  const h = Number(m[1]);
  const mm = Number(m[2]);
  if (mm > 59 || h > 24 || (h === 24 && mm !== 0)) {
    throw new Error(`${field} 不是有效时钟: ${JSON.stringify(value)}`);
  }
  return h * 60 + mm;
}

/** 分钟数（0..1440）格式化为 'HH:MM'；1440 -> '24:00'。 */
export function formatClockFromMinutes(minutes) {
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return `${pad2(h)}:${pad2(m)}`;
}

/** 把朴素 wallMs 描述成 { date, time, weekday, hour, minute }。 */
export function formatWall(wallMs) {
  const d = new Date(wallMs);
  return {
    date: dateKeyFromWall(wallMs),
    time: `${pad2(d.getUTCHours())}:${pad2(d.getUTCMinutes())}`,
    weekday: isoWeekdayOfWall(wallMs),
    hour: d.getUTCHours(),
    minute: d.getUTCMinutes(),
  };
}

export function toIso(epochMs) {
  return new Date(epochMs).toISOString();
}
