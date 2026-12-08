/**
 * 批量定位：
 * 关键思路是「一次建索引，多次纯字符串检索」——
 * 只对正文节点做单次遍历，拼出全文与每个节点的全局起始偏移表；
 * 之后每条批注的第 k 次出现都在全文字符串上完成，
 * 再用二分把全局偏移映射回 (节点, 节点内偏移)，不再触碰任何节点。
 * 因此一次批量定位的节点访问数 = 节点总数，远低于预算 3 × 节点总数。
 */

/** 单次遍历建立全文与偏移表。节点访问数 = nodeCount。 */
export function buildIndex(doc) {
  const starts = new Array(doc.nodeCount);
  const lengths = new Array(doc.nodeCount);
  let text = '';
  for (let i = 0; i < doc.nodeCount; i++) {
    starts[i] = text.length;
    const t = doc.textOf(i); // 计一次访问
    lengths[i] = t.length;
    text += t;
  }
  return { text, starts, lengths };
}

/** 全文 text 中 term 第 occurrence 次（1 基）出现的全局偏移，允许重叠；未命中返回 -1 */
export function nthOccurrence(text, term, occurrence) {
  let from = 0;
  for (let k = 1; ; k++) {
    const at = text.indexOf(term, from);
    if (at === -1) return -1;
    if (k === occurrence) return at;
    from = at + 1; // +1 而非 +term.length，允许重叠匹配
  }
}

/** 非空节点列表：空节点不参与选区端点（与 DOM Range 的惯例一致） */
function nonEmptyNodes(index) {
  const ne = [];
  for (let i = 0; i < index.starts.length; i++) {
    if (index.lengths[i] > 0) {
      ne.push({ node: i, start: index.starts[i], end: index.starts[i] + index.lengths[i] });
    }
  }
  return ne;
}

/**
 * 起点映射：全局偏移 p 落在唯一非空节点 [start, end) 内。
 * 约定：起点偏移满足 0 <= offset < 节点长度。
 */
export function mapStartPosition(ne, p) {
  let lo = 0;
  let hi = ne.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (ne[mid].start <= p) lo = mid;
    else hi = mid - 1;
  }
  return { node: ne[lo].node, offset: p - ne[lo].start };
}

/**
 * 终点映射：全局偏移 p 落在唯一非空节点 (start, end] 内。
 * 约定：终点偏移满足 0 < offset <= 节点长度（终点可落在节点末尾）。
 */
export function mapEndPosition(ne, p) {
  let lo = 0;
  let hi = ne.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (ne[mid].end >= p) hi = mid;
    else lo = mid + 1;
  }
  return { node: ne[lo].node, offset: p - ne[lo].start };
}

function locateFromIndex(index, ne, annotation) {
  const { term, occurrence } = annotation;
  if (typeof term !== 'string' || term.length === 0) {
    return { annotation, found: false, reason: 'invalid-term' };
  }
  if (!Number.isInteger(occurrence) || occurrence < 1) {
    return { annotation, found: false, reason: 'invalid-occurrence' };
  }
  if (ne.length === 0) {
    return { annotation, found: false, reason: 'not-found' };
  }
  const g = nthOccurrence(index.text, term, occurrence);
  if (g === -1) {
    return { annotation, found: false, reason: 'not-found' };
  }
  const end = g + term.length;
  return {
    annotation,
    found: true,
    start: mapStartPosition(ne, g),
    end: mapEndPosition(ne, end),
    text: index.text.slice(g, end), // 选区复制出的原文
    globalStart: g,
    globalEnd: end,
  };
}

/**
 * 高效批量定位：一次建索引（nodeCount 次访问），之后不再访问任何节点。
 * 节点访问数 = nodeCount <= 3 * nodeCount（预算）。
 */
export function batchLocate(doc, annotations) {
  const index = buildIndex(doc);
  const ne = nonEmptyNodes(index);
  return annotations.map((a) => locateFromIndex(index, ne, a));
}

/**
 * 对照用的低效实现：每条批注都重新遍历全部节点拼接全文。
 * 节点访问数 = 批注数 × nodeCount，正是会超出预算的写法。
 * 仅用于演示与测试对照，不要在生产路径使用。
 */
export function naiveBatchLocate(doc, annotations) {
  return annotations.map((a) => {
    const index = buildIndex(doc); // 每条批注都全量遍历一遍节点
    const ne = nonEmptyNodes(index);
    return locateFromIndex(index, ne, a);
  });
}
