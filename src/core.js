/**
 * core.js —— 内部诊断台的纯逻辑层（浏览器 / Node 同构，零依赖、不发起网络请求）。
 *
 * 题面事实（全部以随题合成样例为限）：
 *  1. 两个发布号的压缩包都叫 main，包名本身不能区分版本，必须按“发布号”回到各自版本。
 *  2. 同一行的列 12：旧版属于「折页」，新版属于「印章」。
 *  3. 列 24 起，两版都属于「页尾」。
 *  4. 列 0–7 是「无源引导区」，落在该区的位置必须明确显示「无源」。
 *  5. 每条告警命中“列左侧最近的有效段”：取左边界 start 不晚于命中列、且 start 最大的段；
 *     命中列恰好等于段首时命中该段（列 12 / 列 24 均依赖此包含规则）。
 *
 * 除上述事实外的段（8–11 的“正文前段”、18–23 的“正文后段”）是为边界测试补的合成段，
 * 不与题面任何约束冲突。
 */

export const PACKAGE_NAME = 'main';

export const RELEASE_KEYS = ['old', 'new'];

/**
 * 版本段表。end 为排他上界；Infinity 表示开放到行尾（页尾 24+）。
 * kind:
 *  - source-free : 无源引导区，结论展示为「无源」
 *  - feature     : 版本对应功能段（列 12）
 *  - region      : 普通版面段
 *  - footer      : 页尾段（列 24 起开放）
 */
export const RELEASES = {
  old: {
    key: 'old',
    releaseNo: 'PUB-20260115',
    label: '旧版',
    short: '旧',
    family: '旧代告警（旧页在新版上线后仍可继续发告警）',
    packageName: PACKAGE_NAME,
    segments: [
      {
        id: 'guide',
        name: '无源引导区',
        start: 0,
        end: 8, // 列 0..7
        kind: 'source-free',
        display: '无源',
        note: '0 至 7 列为无源引导区，不绑定任何符号来源',
      },
      {
        id: 'lead',
        name: '正文前段',
        start: 8,
        end: 12, // 列 8..11（合成补段）
        kind: 'region',
        note: '引导区之后、列 12 功能段之前的合成版面段',
      },
      {
        id: 'fold',
        name: '折页',
        start: 12,
        end: 18, // 列 12..17
        kind: 'feature',
        note: '同一行的列 12：旧版属于「折页」',
      },
      {
        id: 'body',
        name: '正文后段',
        start: 18,
        end: 24, // 列 18..23（合成补段）
        kind: 'region',
        note: '列 12 功能段与列 24 页尾之间的合成版面段',
      },
      {
        id: 'footer',
        name: '页尾',
        start: 24,
        end: Number.POSITIVE_INFINITY, // 列 24 起
        kind: 'footer',
        note: '列 24 起，旧版与新版都属于「页尾」',
      },
    ],
  },
  new: {
    key: 'new',
    releaseNo: 'PUB-20261120',
    label: '新版',
    short: '新',
    family: '新代告警',
    packageName: PACKAGE_NAME,
    segments: [
      {
        id: 'guide',
        name: '无源引导区',
        start: 0,
        end: 8,
        kind: 'source-free',
        display: '无源',
        note: '0 至 7 列为无源引导区，不绑定任何符号来源',
      },
      {
        id: 'lead',
        name: '正文前段',
        start: 8,
        end: 12,
        kind: 'region',
        note: '引导区之后、列 12 功能段之前的合成版面段',
      },
      {
        id: 'seal',
        name: '印章',
        start: 12,
        end: 18,
        kind: 'feature',
        note: '同一行的列 12：新版属于「印章」',
      },
      {
        id: 'body',
        name: '正文后段',
        start: 18,
        end: 24,
        kind: 'region',
        note: '列 12 功能段与列 24 页尾之间的合成版面段',
      },
      {
        id: 'footer',
        name: '页尾',
        start: 24,
        end: Number.POSITIVE_INFINITY,
        kind: 'footer',
        note: '列 24 起，旧版与新版都属于「页尾」',
      },
    ],
  },
};

/** 发布号别名：合成发布号、内部 key、中文世代、常见简写都可识别。 */
const RELEASE_ALIASES = new Map([
  ['old', 'old'],
  ['old-release', 'old'],
  ['oldrel', 'old'],
  ['legacy', 'old'],
  ['v1', 'old'],
  ['r1', 'old'],
  ['1', 'old'],
  ['旧', 'old'],
  ['旧版', 'old'],
  ['旧代', 'old'],
  ['旧代告警', 'old'],
  ['pub-20260115', 'old'],
  ['pub_20260115', 'old'],

  ['new', 'new'],
  ['new-release', 'new'],
  ['newrel', 'new'],
  ['current', 'new'],
  ['v2', 'new'],
  ['r2', 'new'],
  ['2', 'new'],
  ['新', 'new'],
  ['新版', 'new'],
  ['新代', 'new'],
  ['新代告警', 'new'],
  ['pub-20261120', 'new'],
  ['pub_20261120', 'new'],
]);

/**
 * 规范化发布号。接受字符串或 {release|releaseNo|key|id} 对象。
 * 永不抛异常：无法识别时返回 { ok:false, reason, value }，由调用方做防御性展示。
 */
export function normalizeRelease(input) {
  if (input === null || input === undefined) {
    return { ok: false, reason: 'release_missing', value: '' };
  }
  let raw = input;
  if (typeof raw === 'object') {
    raw = raw.release ?? raw.releaseNo ?? raw['发布号'] ?? raw.key ?? raw.id ?? '';
  }
  const text = String(raw).trim().toLowerCase();
  if (text === '') return { ok: false, reason: 'release_empty', value: '' };
  const key = RELEASE_ALIASES.get(text);
  if (key) return { ok: true, key, value: text };
  return { ok: false, reason: 'release_unknown', value: text };
}

/** 包号规范化：两个发布号的压缩包都叫 main。 */
export function normalizePackage(input) {
  if (input === null || input === undefined) {
    return { ok: false, reason: 'package_missing', value: '' };
  }
  const text = String(input).trim().toLowerCase();
  if (text === '') return { ok: false, reason: 'package_empty', value: '' };
  if (text !== PACKAGE_NAME) {
    return { ok: false, reason: 'package_mismatch', value: text, expected: PACKAGE_NAME };
  }
  return { ok: true, value: PACKAGE_NAME };
}

function coerceColumnValue(value) {
  if (value === null || value === undefined || value === '') {
    return { ok: false, reason: 'column_missing' };
  }
  if (typeof value === 'number') {
    if (!Number.isFinite(value) || !Number.isInteger(value)) {
      return { ok: false, reason: 'column_not_integer', value };
    }
    if (value < 0) return { ok: false, reason: 'column_negative', value };
    return { ok: true, column: value };
  }
  if (typeof value === 'boolean') return { ok: false, reason: 'column_not_number', value };
  const text = String(value).trim();
  if (/^[+-]?\d+$/.test(text)) {
    const n = Number(text);
    if (n < 0) return { ok: false, reason: 'column_negative', value: text };
    if (!Number.isSafeInteger(n)) return { ok: false, reason: 'column_out_of_safe_range', value: text };
    return { ok: true, column: n };
  }
  return { ok: false, reason: 'column_not_integer', value: text };
}

/**
 * 解析“生成位置”。支持：
 *  - 整数列：12 / "12"
 *  - 数字对象：{ row: 7, column: 12 } 或 { 行:7, 列:12 }
 *  - "行:列"："7:12" / "7：12"
 *  - "r7c12" / "行7列12" / "列12"
 * 返回 { ok:true, row:number|null, column:number } 或 { ok:false, reason, ... }。
 */
export function parsePosition(raw) {
  if (raw === null || raw === undefined || raw === '') {
    return { ok: false, reason: 'position_missing' };
  }

  if (typeof raw === 'number') {
    const c = coerceColumnValue(raw);
    return c.ok ? { ok: true, row: null, column: c.column } : c;
  }

  if (typeof raw === 'object') {
    const rowRaw = raw.row ?? raw.r ?? raw.y ?? raw['行'] ?? null;
    const colRaw = raw.column ?? raw.col ?? raw.x ?? raw['列'] ?? raw['生成位置'] ?? null;
    const c = coerceColumnValue(colRaw);
    if (!c.ok) return c;
    let row = null;
    if (rowRaw !== null && rowRaw !== undefined && rowRaw !== '') {
      const r = coerceColumnValue(rowRaw);
      if (!r.ok) return { ok: false, reason: 'row_invalid', detail: r.reason };
      row = r.column;
    }
    return { ok: true, row, column: c.column };
  }

  const text = String(raw).trim();

  // 列 12 / 列12
  let m = /^列\s*([+-]?\d+)$/.exec(text);
  if (m) return withColumn(m[1]);

  // 行7列12 / r7c12 / R7C12
  m = /^[rR行]\s*([+-]?\d+)\s*[cC列]\s*([+-]?\d+)$/.exec(text);
  if (m) {
    const row = coerceColumnValue(m[1]);
    const col = coerceColumnValue(m[2]);
    if (!row.ok) return { ok: false, reason: 'row_invalid', detail: row.reason };
    if (!col.ok) return col;
    return { ok: true, row: row.column, column: col.column };
  }

  // 7:12 / 7：12 约定为“行:列”
  m = /^([+-]?\d+)\s*[:：]\s*([+-]?\d+)$/.exec(text);
  if (m) {
    const row = coerceColumnValue(m[1]);
    const col = coerceColumnValue(m[2]);
    if (!row.ok) return { ok: false, reason: 'row_invalid', detail: row.reason };
    if (!col.ok) return col;
    return { ok: true, row: row.column, column: col.column };
  }

  // 纯整数列
  return withColumn(text);

  function withColumn(v) {
    const c = coerceColumnValue(v);
    return c.ok ? { ok: true, row: null, column: c.column } : c;
  }
}

/**
 * 在段表中找“命中列左侧最近的有效段”：
 * 所有 start <= column 的段里取 start 最大者（段首即命中时包含该段）。
 * 不依赖段是否连续，因此对稀疏段表同样成立。
 */
export function nearestLeftSegment(segments, column) {
  let best = null;
  for (const seg of segments) {
    if (seg.start <= column && (best === null || seg.start > best.start)) {
      best = seg;
    }
  }
  return best;
}

/** 按已规范化的版本 key 解析一列，返回视图模型。 */
export function resolveColumn(releaseKey, column) {
  const release = RELEASES[releaseKey];
  if (!release) {
    return { status: 'error', stage: 'release', reason: 'release_unknown', releaseKey: releaseKey ?? null };
  }
  if (!Number.isSafeInteger(column) || column < 0) {
    return {
      status: 'invalid',
      stage: 'position',
      reason: Number.isInteger(column) ? 'column_negative' : 'column_invalid',
      releaseKey,
      releaseLabel: release.label,
      column: Number.isFinite(column) ? column : null,
      message: `生成位置列必须是非负整数，收到：${String(column)}`,
    };
  }
  const seg = nearestLeftSegment(release.segments, column);
  if (!seg) {
    return {
      status: 'invalid',
      stage: 'position',
      reason: 'no_left_segment',
      releaseKey,
      releaseLabel: release.label,
      column,
      message: `列 ${column} 左侧没有任何有效段`,
    };
  }
  const sourceFree = seg.kind === 'source-free';
  return {
    status: 'ok',
    releaseKey,
    releaseNo: release.releaseNo,
    releaseLabel: release.label,
    packageName: release.packageName,
    column,
    segmentId: seg.id,
    segmentName: seg.name,
    segmentStart: seg.start,
    segmentEnd: Number.isFinite(seg.end) ? seg.end : null,
    kind: seg.kind,
    // 直接展示给读者/诊断台的结论：无源区一律显式显示「无源」。
    verdict: sourceFree ? '无源' : seg.name,
    sourceFree,
    rule: `列 ${column} 左侧最近有效段 → 列 ${seg.start}「${seg.name}」${
      seg.end === Number.POSITIVE_INFINITY ? '（开放至行尾）' : `（覆盖列 ${seg.start}–${seg.end - 1}）`
    }`,
    note: seg.note ?? '',
  };
}

/**
 * 路由一条告警三元组（发布号、包号、生成位置）。
 * 输入字段兼容中英文键与常见别名；任何坏输入都返回结构化错误而不抛出。
 */
export function routeAlert(alert = {}) {
  const id = alert.id ?? alert.alertId ?? null;
  const symbol = alert.symbol ?? alert.symbolId ?? null;
  const base = {
    id,
    symbol,
    receivedAt: alert.receivedAt ?? null,
    rawRelease: alert.release ?? alert.releaseNo ?? alert['发布号'] ?? null,
    rawPackage: alert.package ?? alert.packageName ?? alert['包号'] ?? null,
    rawPosition: alert.position ?? alert.column ?? alert['生成位置'] ?? alert['列'] ?? null,
  };

  const rel = normalizeRelease(base.rawRelease);
  if (!rel.ok) {
    return {
      ...base,
      status: 'invalid',
      stage: 'release',
      reason: rel.reason,
      message: `无法识别发布号（${rel.reason}）：${rel.value || '(空)'}；告警未进入任何版本`,
    };
  }

  const pkg = normalizePackage(base.rawPackage);
  if (!pkg.ok) {
    return {
      ...base,
      status: 'invalid',
      stage: 'package',
      releaseKey: rel.key,
      releaseNo: RELEASES[rel.key].releaseNo,
      releaseLabel: RELEASES[rel.key].label,
      reason: pkg.reason,
      message:
        pkg.reason === 'package_mismatch'
          ? `包号「${pkg.value}」不是两个发布号共用的压缩包名 main，无法按题面路由`
          : '缺少包号；两个发布号的压缩包都叫 main',
    };
  }

  const pos = parsePosition(base.rawPosition);
  if (!pos.ok) {
    return {
      ...base,
      status: 'invalid',
      stage: 'position',
      releaseKey: rel.key,
      releaseNo: RELEASES[rel.key].releaseNo,
      releaseLabel: RELEASES[rel.key].label,
      packageName: pkg.value,
      reason: pos.reason,
      message: `生成位置无法解析（${pos.reason}）：${String(base.rawPosition)}`,
    };
  }

  const routed = resolveColumn(rel.key, pos.column);
  return {
    ...base,
    ...routed,
    package: pkg.value,
    row: pos.row,
    positionText: pos.row !== null ? `行 ${pos.row} / 列 ${pos.column}` : `列 ${pos.column}`,
  };
}

/** 供 UI / 报告使用的结论分类计数。 */
export function summarizeRows(rows) {
  const summary = {
    total: rows.length,
    ok: 0,
    invalid: 0,
    byVerdict: {},
    byRelease: { old: 0, new: 0 },
    sourceFree: 0,
  };
  for (const row of rows) {
    if (row.status === 'ok') {
      summary.ok += 1;
      summary.byRelease[row.releaseKey] = (summary.byRelease[row.releaseKey] ?? 0) + 1;
      summary.byVerdict[row.verdict] = (summary.byVerdict[row.verdict] ?? 0) + 1;
      if (row.sourceFree) summary.sourceFree += 1;
    } else {
      summary.invalid += 1;
      summary.byVerdict['(无效)'] = (summary.byVerdict['(无效)'] ?? 0) + 1;
    }
  }
  return summary;
}
