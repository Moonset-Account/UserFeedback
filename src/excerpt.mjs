/**
 * 保密搜索结果摘录组件。
 *
 * 所有偏移均按 Unicode 码点（code point）计数，而非 UTF-16 码元。
 *
 * 处理流程：
 * 1. 受限区间（restricted）中相接或相交的段合并为一段，每段在公开文本中
 *    替换为固定占位符 PLACEHOLDER（长度恒定，与原段长度、内容无关）。
 * 2. 命中（hits）只要与合并后的受限段相交（共享至少一个码点），
 *    整段撤去高亮；仅在边界相接不算碰到。
 * 3. 剩余命中映射到公开文本坐标，重叠或相接的命中合并，只显示一次。
 * 4. 前后文预算（context）在公开文本上按码点计算；多个窗口重叠时合并，
 *    不相交的片段以省略号 ELLIPSIS 连接。
 *
 * 公开结果只含 { text, highlights }，不携带原偏移、敏感段长度或隐藏命中数。
 * 审核映射（audit）通过 createExcerptWithAudit 单独获取，用于内部追溯。
 */

/** 固定占位符：单个码点，与受限段长度和内容无关。 */
export const PLACEHOLDER = "█"; // U+2588 FULL BLOCK

/** 不相交摘录片段之间的连接符。 */
export const ELLIPSIS = "…"; // U+2026 HORIZONTAL ELLIPSIS

function toCodePoints(s) {
  return Array.from(s);
}

function validateInterval(iv, n, name) {
  if (iv === null || typeof iv !== "object") {
    throw new TypeError(`${name}: 区间必须是 {start, end} 对象`);
  }
  const { start, end } = iv;
  if (!Number.isInteger(start) || !Number.isInteger(end)) {
    throw new TypeError(`${name}: start/end 必须是整数（码点偏移）`);
  }
  if (start < 0 || end > n || start > end) {
    throw new RangeError(
      `${name}: 区间 [${start}, ${end}) 超出 [0, ${n}] 或 start > end`
    );
  }
  return { start, end };
}

/** 排序后合并相接或相交的区间（半开区间，start <= last.end 即合并）。 */
function mergeIntervals(intervals) {
  const sorted = [...intervals].sort((a, b) => a.start - b.start || a.end - b.end);
  const merged = [];
  for (const iv of sorted) {
    const last = merged[merged.length - 1];
    if (last && iv.start <= last.end) {
      if (iv.end > last.end) last.end = iv.end;
    } else {
      merged.push({ start: iv.start, end: iv.end });
    }
  }
  return merged;
}

function compute({ text, restricted = [], hits = [], context = 0 }) {
  if (typeof text !== "string") {
    throw new TypeError("text 必须是字符串");
  }
  if (!Number.isInteger(context) || context < 0) {
    throw new RangeError("context 必须是非负整数（码点数）");
  }
  if (!Array.isArray(restricted) || !Array.isArray(hits)) {
    throw new TypeError("restricted 和 hits 必须是数组");
  }

  const cps = toCodePoints(text);
  const n = cps.length;

  // 1. 校验并合并受限段（丢弃零长段，相接/相交合并）。
  const segs = mergeIntervals(
    restricted
      .map((iv) => validateInterval(iv, n, "restricted"))
      .filter((iv) => iv.end > iv.start)
  );

  // 2. 构造公开文本与审核映射。
  const publicCps = [];
  const publicToOrig = []; // 公开文本每个码点 -> 原文码点索引（占位符 -> 段起始）
  const auditSegments = [];
  let i = 0;
  for (const seg of segs) {
    for (; i < seg.start; i++) {
      publicCps.push(cps[i]);
      publicToOrig.push(i);
    }
    seg.publicStart = publicCps.length;
    publicCps.push(PLACEHOLDER);
    publicToOrig.push(seg.start);
    auditSegments.push({
      publicStart: seg.publicStart,
      publicEnd: seg.publicStart + 1,
      originalStart: seg.start,
      originalEnd: seg.end,
    });
    i = seg.end;
  }
  for (; i < n; i++) {
    publicCps.push(cps[i]);
    publicToOrig.push(i);
  }
  const publicText = publicCps.join("");
  const publicLen = publicCps.length;

  // 原文偏移 -> 公开文本偏移。严格落在受限段内部的偏移钳制到占位符位置。
  function origToPublic(o) {
    let pub = o;
    for (const seg of segs) {
      if (o <= seg.start) break;
      if (o < seg.end) return seg.publicStart;
      pub -= seg.end - seg.start - 1;
    }
    return pub;
  }

  // 3. 命中校验；零长命中丢弃；与受限段相交（共享至少一个码点）的命中
  //    整段撤去高亮。仅在边界相接（半开区间端点相等）不算碰到。
  const touchesRestricted = (h) =>
    segs.some((seg) => h.start < seg.end && seg.start < h.end);
  const publicHits = mergeIntervals(
    hits
      .map((iv) => validateInterval(iv, n, "hits"))
      .filter((iv) => iv.end > iv.start)
      .filter((iv) => !touchesRestricted(iv))
      .map((iv) => ({ start: origToPublic(iv.start), end: origToPublic(iv.end) }))
  );

  // 4. 前后文窗口在公开文本上计算；重叠/相接窗口合并；片段以省略号连接。
  const windows = mergeIntervals(
    publicHits.map((h) => ({
      start: Math.max(0, h.start - context),
      end: Math.min(publicLen, h.end + context),
    }))
  );

  const excerptCps = [];
  const excerptMap = []; // 摘录每个码点 -> 原文码点索引；省略号 -> null
  const excerptHighlights = [];
  let hitIdx = 0;
  for (let w = 0; w < windows.length; w++) {
    if (w > 0) {
      excerptCps.push(ELLIPSIS);
      excerptMap.push(null);
    }
    const base = excerptCps.length;
    const win = windows[w];
    for (let p = win.start; p < win.end; p++) {
      excerptCps.push(publicCps[p]);
      excerptMap.push(publicToOrig[p]);
    }
    while (hitIdx < publicHits.length && publicHits[hitIdx].end <= win.end) {
      const h = publicHits[hitIdx];
      if (h.start >= win.start) {
        excerptHighlights.push({ start: base + (h.start - win.start), end: base + (h.end - win.start) });
      }
      hitIdx++;
    }
  }

  return {
    pub: { text: excerptCps.join(""), highlights: excerptHighlights },
    audit: {
      placeholder: PLACEHOLDER,
      publicLength: publicLen,
      segments: auditSegments,
      map: excerptMap,
    },
  };
}

/**
 * 公开接口：返回可显示的摘录与公开文本内的高亮坐标。
 * 返回值为全新对象，仅含 { text, highlights }，不含原偏移、
 * 敏感段长度或隐藏命中数。
 *
 * @param {{text: string, restricted?: Array<{start:number,end:number}>,
 *          hits?: Array<{start:number,end:number}>, context?: number}} input
 * @returns {{text: string, highlights: Array<{start:number,end:number}>}}
 */
export function createExcerpt(input) {
  return compute(input).pub;
}

/**
 * 内部审核接口：除公开摘录外，另返回映射，用于把公开字符追溯回原文。
 * audit.map[i] 为摘录第 i 个码点对应的原文码点索引；省略号连接符为 null，
 * 占位符码点映射到其受限段的起始索引。audit.segments 记录各受限段的
 * 公开/原文坐标。此接口含敏感信息，不得对外暴露。
 *
 * @returns {{excerpt: {text:string, highlights:Array}, audit: object}}
 */
export function createExcerptWithAudit(input) {
  const { pub, audit } = compute(input);
  return { excerpt: pub, audit };
}
