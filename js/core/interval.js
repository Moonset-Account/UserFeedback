// 印版曝光区间并集的纯函数核心。
// 零依赖、不碰 DOM / Performance，可同时被浏览器页面与 Node 测试引用。
//
// 约定：区间一律为半开区间 [start, end)，单位为合成毫秒（相对整场零点）。
// 半开区间在端点相接时（如 [3,8) 与 [8,10)）并集连续，合并条件为 next.start <= last.end。

export class IntervalError extends Error {
  constructor(message) {
    super(message);
    this.name = 'IntervalError';
  }
}

/** 把数组 [start,end] 或对象 {start,end,label} 规范化为 {start,end,label?}。 */
export function toInterval(input, index = 0) {
  let start;
  let end;
  let label;

  if (Array.isArray(input)) {
    [start, end] = input;
    label = input[2];
  } else if (input !== null && typeof input === 'object') {
    start = input.start;
    end = input.end;
    label = input.label ?? input.name ?? input.tag;
  } else {
    throw new IntervalError(`第 ${index + 1} 条区间格式无法识别：${String(input)}`);
  }

  start = Number(start);
  end = Number(end);
  if (!Number.isFinite(start) || !Number.isFinite(end)) {
    throw new IntervalError(`第 ${index + 1} 条区间的起止时刻必须是有限数字`);
  }
  if (end < start) {
    throw new IntervalError(`第 ${index + 1} 条区间非法：end(${end}) < start(${start})`);
  }

  const out = { start, end };
  if (label !== undefined && label !== null && String(label) !== '') {
    out.label = String(label);
  }
  return out;
}

/** 空区间判定：[12,12) 这类零长度记录贡献 0。 */
export function isEmptyInterval(iv) {
  return iv.end <= iv.start;
}

/**
 * 求若干半开区间的并集（合并重叠与端点相接）。
 * 返回按起点排序、互不相交的合并段数组 [{start,end}]。
 * 交集只计一次；零长度区间先被丢弃；输入顺序任意。
 */
export function mergeIntervals(inputs) {
  if (!Array.isArray(inputs)) {
    throw new IntervalError('mergeIntervals 的入参必须是区间数组');
  }

  const valid = inputs
    .map((raw, i) => toInterval(raw, i))
    .filter((iv) => iv.end > iv.start) // [12,12) 不参与并集长度
    .sort((a, b) => (a.start - b.start) || (a.end - b.end));

  const merged = [];
  for (const iv of valid) {
    const last = merged[merged.length - 1];
    if (!last || iv.start > last.end) {
      // 不相交（注意半开语义下 iv.start === last.end 属于相接，走合并分支）
      merged.push({ start: iv.start, end: iv.end });
    } else if (iv.end > last.end) {
      // 重叠或包含：扩展右端点，交集只保留一次
      last.end = iv.end;
    }
  }
  return merged;
}

/** 并集总时长（毫秒）。 */
export function unionDuration(inputs) {
  return mergeIntervals(inputs).reduce((sum, iv) => sum + (iv.end - iv.start), 0);
}

/** 汇总一份输入：原始条数、空区间条数、合并段、总时长。 */
export function summarizeIntervals(inputs) {
  const normalized = inputs.map((raw, i) => toInterval(raw, i));
  const merged = mergeIntervals(normalized);
  const emptyCount = normalized.filter(isEmptyInterval).length;
  const totalMs = merged.reduce((sum, iv) => sum + (iv.end - iv.start), 0);
  return {
    rawCount: normalized.length,
    emptyCount,
    validCount: normalized.length - emptyCount,
    merged,
    totalMs,
  };
}

/** 把浮点结果规整到 6 位小数，消除 0.1+0.2 类显示噪声。 */
export function roundMs(value, digits = 6) {
  const factor = 10 ** digits;
  return Math.round((value + Number.EPSILON) * factor) / factor;
}

/** 人类可读毫秒数：整数不带小数点，非整数去掉多余尾零。 */
export function formatMs(value) {
  const r = roundMs(Number(value));
  return Number.isInteger(r) ? String(r) : r.toFixed(6).replace(/0+$/, '').replace(/\.$/, '');
}

/**
 * 由标签开/关事件流重建曝光区间。
 *
 * 关键契约：不假设“打开顺序”与“关闭顺序”一致——
 *  - 嵌套场景关闭顺序与打开顺序相反（A 开、B 开、B 关、A 关）；
 *  - 交叉场景关闭顺序与打开顺序相同（A 开、B 开、A 关、B 关）。
 * 跨标签的事件顺序完全无关；同一标签多次打开时按各自 FIFO 配对
 * （短标签名在一轮内可被多条记录复用）。
 *
 * @returns {{ intervals: Array<{label?:string,start:number,end:number}>, warnings: string[] }}
 */
export function intervalsFromEvents(events) {
  if (!Array.isArray(events)) {
    throw new IntervalError('intervalsFromEvents 的入参必须是事件数组');
  }

  /** @type {Map<string, number[]>} 每个标签尚未关闭的打开时刻队列 */
  const openQueues = new Map();
  const intervals = [];
  const warnings = [];

  events.forEach((ev, i) => {
    if (!ev || typeof ev !== 'object') {
      throw new IntervalError(`第 ${i + 1} 个标签事件格式无效`);
    }
    const t = Number(ev.t ?? ev.time ?? ev.timestamp);
    if (!Number.isFinite(t)) {
      throw new IntervalError(`第 ${i + 1} 个标签事件的时刻无效`);
    }
    const label = String(ev.label ?? ev.name ?? '');
    const kind = String(ev.kind ?? ev.type ?? '').toLowerCase();

    if (kind === 'open' || kind === 'start' || kind === 'mark-open') {
      if (!openQueues.has(label)) openQueues.set(label, []);
      openQueues.get(label).push(t);
      return;
    }

    if (kind === 'close' || kind === 'end' || kind === 'mark-close') {
      const queue = openQueues.get(label);
      if (!queue || queue.length === 0) {
        warnings.push(`标签「${label || '(空)'}」在 t=${formatMs(t)} 的关闭事件没有匹配的打开事件，已忽略`);
        return;
      }
      const start = queue.shift();
      if (t < start) {
        warnings.push(`标签「${label}」关闭时刻 ${formatMs(t)} 早于打开时刻 ${formatMs(start)}，按原始端点保留`);
      }
      intervals.push({ label: label || undefined, start, end: t });
      return;
    }

    throw new IntervalError(`第 ${i + 1} 个事件的 kind 必须是 open/close，收到：${String(ev.kind ?? ev.type)}`);
  });

  for (const [label, queue] of openQueues) {
    for (const start of queue) {
      warnings.push(`标签「${label || '(空)'}」自 t=${formatMs(start)} 打开后缺少关闭事件，未生成区间`);
    }
  }

  return { intervals, warnings };
}

/**
 * 解析文本框中的区间，每行一条。支持：
 *   [0,7)  [0,7]  (0,7)  0,7  0，7  0 7
 * 支持 # 开头的注释行与空行。
 * @returns {{ intervals: Array, errors: string[] }}
 */
export function parseIntervalText(text) {
  const intervals = [];
  const errors = [];
  const lines = String(text ?? '').split(/\r?\n/);
  const pattern = /^\s*[\[\(]?\s*(-?\d+(?:\.\d+)?)\s*[,，\s]\s*(-?\d+(?:\.\d+)?)\s*[\]\)]?\s*$/;

  lines.forEach((line, idx) => {
    const raw = line.trim();
    if (!raw || raw.startsWith('#') || raw.startsWith('//')) return;
    const m = raw.match(pattern);
    if (!m) {
      errors.push(`第 ${idx + 1} 行无法解析：${raw}`);
      return;
    }
    try {
      intervals.push(toInterval([Number(m[1]), Number(m[2])], idx));
    } catch (e) {
      errors.push(e.message);
    }
  });

  return { intervals, errors };
}
