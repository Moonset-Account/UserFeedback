// 访客凭证：签发、查询周可用 UTC 区间计算、逐次准入校验。
//
// 公开能力：
//   issueCredential(spec)             签发不可变凭证记录
//   computeUsableIntervals(cred, q)   计算查询周/查询区间内真正可用的 UTC 区间
//   checkAdmission(cred, at)          对某一绝对时刻做准入判定，并给出依据
//
// 流水线（对每个“时段实例 = 周时段 × 开始本地日期”）：
//   1. 按开始日本地星期匹配；
//   2. 开始日落在节假日 -> 整个实例剔除（跨午夜也只看开始日）；
//   3. 本地墙钟区间经时区表映射为真实 UTC 段（春季跳空自动消失，
//      秋季重复小时按签发时 fallOccurrence 保留 first/second/both）；
//   4. 用绝对时间的临时闭馆区间优先扣除；
//   5. 与凭证有效期求交；
//   6. 合并相交/相接段，输出区间与带来源的原子段。

import { createTimezone, isTimezone } from './timezone.mjs';
import {
  normalizeWindows,
  normalizeHolidays,
  normalizeClosures,
  buildWindowInstance,
  dateMatchesWindowWeekday,
} from './schedule.mjs';
import { subtractPieces, clipPieces, mergePieces } from './interval.mjs';
import {
  MINUTE_MS,
  DAY_MS,
  toEpochMs,
  toIso,
  parseDateKey,
  addDaysKey,
  dateKeyFromWall,
} from './date-utils.mjs';

const FALL_CHOICES = new Set(['first', 'second', 'both']);
let credentialSeq = 0;

function resolveTimezone(spec) {
  const tzInput = spec.timezone ?? spec.tz;
  if (isTimezone(tzInput)) return tzInput;
  if (tzInput && typeof tzInput === 'object') {
    return createTimezone(tzInput);
  }
  // 也允许把变更表直接平铺在签发规格上。
  return createTimezone({
    transitions: spec.transitions,
    initialOffsetMin: spec.initialOffsetMin,
  });
}

/**
 * 签发访客凭证。
 * @param {object} spec
 * @param {object|import('./timezone.mjs').TimezoneTable} spec.timezone
 *        时区变更表配置 { transitions:[{at,beforeOffsetMin,afterOffsetMin}], initialOffsetMin? }
 *        或 createTimezone() 的返回值。
 * @param {Array} spec.windows 每周本地时段（见 schedule.mjs）。
 * @param {Array<string|{date:string}>} [spec.holidays] 本地节假日日期键。
 * @param {Array<{start,end,reason?}>} [spec.closures] 临时闭馆（绝对 UTC 区间）。
 * @param {'first'|'second'|'both'} [spec.fallOccurrence='both']
 *        秋季重复小时授权：第一次 / 第二次 / 两次。
 * @param {number|Date|string} [spec.validFrom] 凭证生效绝对时刻（含）。
 * @param {number|Date|string} [spec.validTo] 凭证失效绝对时刻（不含）。
 */
export function issueCredential(spec) {
  if (!spec || typeof spec !== 'object') {
    throw new Error('issueCredential(spec): 签发规格必须是对象');
  }
  const tz = resolveTimezone(spec);
  const windows = normalizeWindows(spec.windows);
  const holidays = normalizeHolidays(spec.holidays);
  const closures = normalizeClosures(spec.closures);

  const fallOccurrence = spec.fallOccurrence ?? 'both';
  if (!FALL_CHOICES.has(fallOccurrence)) {
    throw new Error(
      `fallOccurrence 必须是 'first' | 'second' | 'both'，收到 ${JSON.stringify(fallOccurrence)}`,
    );
  }

  const validity = {
    from: spec.validFrom !== undefined && spec.validFrom !== null
      ? toEpochMs(spec.validFrom, 'validFrom')
      : null,
    to: spec.validTo !== undefined && spec.validTo !== null
      ? toEpochMs(spec.validTo, 'validTo')
      : null,
  };
  if (validity.from !== null && validity.to !== null && validity.from >= validity.to) {
    throw new Error('validFrom 必须严格早于 validTo');
  }

  credentialSeq += 1;
  const id = spec.id ?? `vc-${Date.now().toString(36)}-${credentialSeq.toString(36)}`;
  const issuedAt = spec.issuedAt !== undefined ? toEpochMs(spec.issuedAt, 'issuedAt') : Date.now();

  const credential = {
    kind: 'visitor-credential',
    schemaVersion: 1,
    id,
    subject: spec.subject ?? null,
    issuedAt,
    timezone: tz,
    windows,
    holidays,
    closures,
    fallOccurrence,
    validity,
    metadata: spec.metadata ?? null,

    /** 便捷方法：计算本凭证在查询周的可用区间。 */
    intervals(query) {
      return computeUsableIntervals(credential, query);
    },
    /** 便捷方法：对某时刻做准入校验。 */
    check(at) {
      return checkAdmission(credential, at);
    },
  };

  return Object.freeze(credential);
}

function assertCredential(cred) {
  if (!cred || cred.kind !== 'visitor-credential' || !cred.timezone || !Array.isArray(cred.windows)) {
    throw new Error('checkAdmission/computeUsableIntervals 需要 issueCredential() 签发的凭证');
  }
}

/** 解析查询条件 -> { kind, descriptor, dates, range? }。 */
function resolveQuery(query, cred) {
  // 允许直接传 'YYYY-MM-DD' 作为 weekStart。
  if (typeof query === 'string') query = { weekStart: query };
  const q = query ?? {};

  if (q.weekStart !== undefined && q.weekStart !== null) {
    const weekStart = typeof q.weekStart === 'string' ? q.weekStart.trim() : q.weekStart;
    parseDateKey(weekStart, 'query.weekStart'); // 校验
    const dates = Array.from({ length: 7 }, (_, i) => addDaysKey(weekStart, i));
    return {
      kind: 'week',
      dates,
      descriptor: { type: 'week', weekStart, dates: [...dates] },
    };
  }

  if (q.from !== undefined || q.to !== undefined) {
    if (q.from === undefined || q.from === null || q.to === undefined || q.to === null) {
      throw new Error('区间查询需要同时提供 { from, to }（绝对时间）');
    }
    const from = toEpochMs(q.from, 'query.from');
    const to = toEpochMs(q.to, 'query.to');
    if (from >= to) throw new Error('query.from 必须严格早于 query.to');
    // 用两端的本地日期向外各扩一天，覆盖跨午夜时段与转换点。
    const wallFrom = from + cred.timezone.offsetAt(from) * MINUTE_MS;
    const wallTo = to + cred.timezone.offsetAt(to) * MINUTE_MS;
    const first = addDaysKey(dateKeyFromWall(wallFrom), -1);
    const last = addDaysKey(dateKeyFromWall(wallTo), 1);
    const dates = [];
    for (let k = first; ; k = addDaysKey(k, 1)) {
      dates.push(k);
      if (k === last) break;
    }
    return {
      kind: 'range',
      dates,
      range: { start: from, end: to },
      descriptor: { type: 'range', from: toIso(from), to: toIso(to), fromMs: from, toMs: to },
    };
  }

  throw new Error("查询需要 { weekStart: 'YYYY-MM-DD' } 或 { from, to } 绝对区间");
}

/** 计算某个开始日期下所有匹配时段实例的最终片段与剔除记录。 */
function buildDayPieces(cred, dateKey) {
  const pieces = [];
  const excludedInstances = [];

  for (const window of cred.windows) {
    if (!dateMatchesWindowWeekday(dateKey, window)) continue;
    const instance = buildWindowInstance(window, dateKey);
    const source = {
      windowIndex: window.index,
      windowId: window.id,
      localDate: dateKey,
      weekday: window.weekday,
      crossesMidnight: instance.crossesMidnight,
      startWall: instance.startWall.time,
      endWall: instance.endWall.time,
    };

    if (cred.holidays.has(dateKey)) {
      excludedInstances.push({
        reason: 'holiday',
        localDate: dateKey,
        windowIndex: window.index,
        windowId: window.id,
        weekday: window.weekday,
        crossesMidnight: instance.crossesMidnight,
      });
      continue;
    }

    // 1) 本地墙钟区间 -> 真实 UTC 段（已含春季跳空剔除与秋季选择）。
    const mapped = cred.timezone.mapWallInterval(instance.wallStart, instance.wallEnd, {
      fallOccurrence: cred.fallOccurrence,
    });
    let dayPieces = mapped.map((seg) => ({ ...seg, sources: [source] }));

    // 2) 临时闭馆按绝对时间优先扣除。
    if (cred.closures.length > 0) {
      dayPieces = subtractPieces(dayPieces, cred.closures);
    }

    // 3) 凭证有效期求交。
    const validityRange = {
      start: cred.validity.from ?? -Infinity,
      end: cred.validity.to ?? Infinity,
    };
    dayPieces = clipPieces(dayPieces, validityRange);

    pieces.push(...dayPieces);
  }

  return { pieces, excludedInstances };
}

function publicInterval(iv) {
  return {
    start: iv.start,
    end: iv.end,
    startIso: toIso(iv.start),
    endIso: toIso(iv.end),
    durationMinutes: Math.round((iv.end - iv.start) / MINUTE_MS),
    localDate: iv.sources[0]?.localDate ?? null,
    weekday: iv.sources[0]?.weekday ?? null,
    sources: iv.sources,
  };
}

/**
 * 计算凭证在查询周（或显式绝对区间）内真正可用的 UTC 区间。
 *
 * @param {object} cred issueCredential 返回的凭证。
 * @param {{weekStart?:string, from?:number|Date|string, to?:number|Date|string}} [query]
 *   weekStart 建议传查询周的周一日期键；周模式按“时段开始日”枚举周一..周日，
 *   跨午夜延伸到次晨的部分完整保留（节假日也按开始日归属）。
 * @returns {{
 *   credentialId:string, fallOccurrence:string, query:object,
 *   intervals: Array<object>, segments: Array<object>, excludedInstances: Array<object>
 * }}
 *   intervals：合并相交/相接后的最终可用 UTC 区间；
 *   segments：扣除闭馆/有效期、未合并的原子段（带 sources）。
 */
export function computeUsableIntervals(cred, query) {
  assertCredential(cred);
  const resolved = resolveQuery(query, cred);

  const segments = [];
  const excludedInstances = [];
  for (const dateKey of resolved.dates) {
    const day = buildDayPieces(cred, dateKey);
    segments.push(...day.pieces);
    excludedInstances.push(...day.excludedInstances);
  }

  let clipped = segments;
  if (resolved.kind === 'range') {
    clipped = clipPieces(segments, resolved.range);
  }
  clipped.sort((a, b) => (a.start - b.start) || (a.end - b.end));

  const merged = mergePieces(clipped).map(publicInterval);
  const atomic = clipped.map(publicInterval);

  return {
    credentialId: cred.id,
    schemaVersion: cred.schemaVersion,
    fallOccurrence: cred.fallOccurrence,
    query: resolved.descriptor,
    intervals: merged,
    segments: atomic,
    excludedInstances,
    closures: cred.closures.map((c) => ({ id: c.id, start: c.start, end: c.end, startIso: toIso(c.start), endIso: toIso(c.end), reason: c.reason })),
  };
}

function deny(base, reason, extra = {}) {
  return { ...base, allowed: false, reason, ...extra };
}

function basisFromSource(source, desc) {
  return {
    localDate: source.localDate,
    weekday: source.weekday,
    windowIndex: source.windowIndex,
    windowId: source.windowId,
    crossesMidnight: source.crossesMidnight,
    currentLocalDate: desc.local.date,
    currentLocalTime: desc.local.time,
    repeatedHour: desc.repeatedHour,
    occurrence: desc.occurrence,
    fold: desc.fold,
  };
}

/**
 * 对一次准入时刻做校验。
 * @returns {object} 统一结果：
 *   { allowed, reason, at, atIso, local:{date,time,weekday}, offsetMin,
 *     repeatedHour, occurrence, basis?, closure?, matchedInterval? }
 * reason: 'ok' | 'credential_not_yet_valid' | 'credential_expired' |
 *         'temporarily_closed' | 'holiday' | 'fall_occurrence_not_selected' |
 *         'outside_weekly_schedule'
 */
export function checkAdmission(cred, at) {
  assertCredential(cred);
  const utcMs = toEpochMs(at, 'at');
  const desc = cred.timezone.describeAt(utcMs);

  const base = {
    credentialId: cred.id,
    at: utcMs,
    atIso: toIso(utcMs),
    offsetMin: desc.offsetMin,
    local: desc.local,
    repeatedHour: desc.repeatedHour,
    occurrence: desc.occurrence,
    fall: desc.fold,
  };

  // 0) 凭证自身有效期（绝对时间，半开）。
  if (cred.validity.from !== null && utcMs < cred.validity.from) {
    return deny(base, 'credential_not_yet_valid', {
      validFromIso: toIso(cred.validity.from),
      basis: null,
    });
  }
  if (cred.validity.to !== null && utcMs >= cred.validity.to) {
    return deny(base, 'credential_expired', {
      validToIso: toIso(cred.validity.to),
      basis: null,
    });
  }

  // 1) 临时闭馆按绝对时间优先扣除：命中闭馆区间直接拒绝。
  const closure = cred.closures.find((c) => c.start <= utcMs && utcMs < c.end);
  if (closure) {
    return deny(base, 'temporarily_closed', {
      closure: { id: closure.id, startIso: toIso(closure.start), endIso: toIso(closure.end), reason: closure.reason },
      basis: null,
    });
  }

  // 2) 候选开始日：当前本地日 + 前一天。
  //    时段时长不超过 24h，跨午夜实例只可能始于当前日或前一本地日。
  const currentDate = desc.local.date;
  const candidateDates = [currentDate, addDaysKey(currentDate, -1)];

  let blockedDiagnostic = null;
  const allowedHits = [];

  for (const dateKey of candidateDates) {
    for (const window of cred.windows) {
      if (!dateMatchesWindowWeekday(dateKey, window)) continue;
      const instance = buildWindowInstance(window, dateKey);

      // 用 'both' 取得该墙钟区间的全部真实表示（含被签发选择排除的那次重复），
      // 以便给出精确的拒绝原因与序号。
      const allRepresentations = cred.timezone.mapWallInterval(
        instance.wallStart,
        instance.wallEnd,
        { fallOccurrence: 'both' },
      );
      const hit = allRepresentations.find((s) => s.start <= utcMs && utcMs < s.end);
      if (!hit) continue;

      const source = {
        windowIndex: window.index,
        windowId: window.id,
        localDate: dateKey, // 依据的归属当地日期 = 时段开始日（跨午夜规则）
        weekday: window.weekday,
        crossesMidnight: instance.crossesMidnight,
      };
      const basis = basisFromSource(source, desc);

      // 节假日按开始日判断。
      if (cred.holidays.has(dateKey)) {
        blockedDiagnostic = blockedDiagnostic ?? { reason: 'holiday', basis };
        continue;
      }

      // 秋季重复小时的签发选择。
      const occ = desc.occurrence;
      const occurrenceAuthorized =
        cred.fallOccurrence === 'both' ||
        (cred.fallOccurrence === 'first' && occ === 1) ||
        (cred.fallOccurrence === 'second' && occ === 2) ||
        occ === null;

      if (!occurrenceAuthorized) {
        blockedDiagnostic = blockedDiagnostic ?? {
          reason: 'fall_occurrence_not_selected',
          basis: { ...basis, selectedFallOccurrence: cred.fallOccurrence },
        };
        continue;
      }

      // 闭馆已在前面整体判定；这里再确认该命中片段确实未被闭馆扣除
      // （闭馆表命中即已返回，正常不会走到这里，保留防御性检查）。
      const inClosure = cred.closures.some((c) => c.start <= utcMs && utcMs < c.end);
      if (inClosure) {
        blockedDiagnostic = blockedDiagnostic ?? { reason: 'temporarily_closed', basis };
        continue;
      }

      allowedHits.push({ basis, segment: hit });
    }
  }

  if (allowedHits.length > 0) {
    // 多个时段重叠时取第一个命中作为依据；所有命中都已通过全部规则。
    const match = allowedHits[0];
    return {
      ...base,
      allowed: true,
      reason: 'ok',
      basis: match.basis,
      matchedInterval: {
        start: match.segment.start,
        end: match.segment.end,
        startIso: toIso(match.segment.start),
        endIso: toIso(match.segment.end),
      },
    };
  }

  if (blockedDiagnostic) {
    return deny(base, blockedDiagnostic.reason, { basis: blockedDiagnostic.basis });
  }

  return deny(base, 'outside_weekly_schedule', { basis: null });
}

/** 便捷别名：语义化的“准入判定”。 */
export const verifyAdmission = checkAdmission;

// 重新导出常用工具，方便调用方只依赖入口。
export { mergeIntervals, subtractIntervals } from './interval.mjs';
export { createTimezone } from './timezone.mjs';
export {
  parseDateKey,
  parseClockToMinutes,
  dateKeyFromWall,
  addDaysKey,
  isoWeekdayOfDateKey,
  formatWall,
  toIso,
} from './date-utils.mjs';
export { DAY_MS, HOUR_MS, MINUTE_MS } from './date-utils.mjs';
