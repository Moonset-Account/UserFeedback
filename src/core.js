/*!
 * ClipGuard 核心：混合权限文档的授权剪贴提取（纯逻辑，无 DOM 依赖）
 * 模型：文档被拍平为有序 run 序列（文本 run / 换行 run），每个 run 带
 * visibility=public|private 与内部编号 nid。位置均为 UTF-16 码元偏移。
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  } else {
    root.ClipGuardCore = api;
  }
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  // 内部编号形态，例如 nid-0007；公开输出在任何位置都不得匹配
  const INTERNAL_ID_PATTERN = /nid-\d{4}/;

  // 归一化逆向选区：anchor/focus 顺序无关，统一为 [start, end]
  function normalize(anchorPos, focusPos) {
    const a = Number(anchorPos);
    const f = Number(focusPos);
    if (!Number.isInteger(a) || !Number.isInteger(f)) {
      throw new TypeError('选区位置必须为整数码元偏移');
    }
    return a <= f ? [a, f] : [f, a];
  }

  // 为每个 run 计算全局 [start, end) 区间
  function buildIndex(doc) {
    let pos = 0;
    const runs = doc.runs.map(function (run) {
      const start = pos;
      const end = pos + run.text.length;
      pos = end;
      return Object.assign({}, run, { start: start, end: end });
    });
    return { runs: runs, length: pos };
  }

  function isHighSurrogate(ch) {
    return ch >= 0xD800 && ch <= 0xDBFF;
  }
  function isLowSurrogate(ch) {
    return ch >= 0xDC00 && ch <= 0xDFFF;
  }

  // 边界不得切开代理对（emoji 等星型字符占两个 UTF-16 码元）
  function isBoundarySafe(text, offset) {
    if (offset < 0 || offset > text.length) return false;
    if (offset > 0 && offset < text.length) {
      const before = text.charCodeAt(offset - 1);
      const at = text.charCodeAt(offset);
      if (isHighSurrogate(before) && isLowSurrogate(at)) return false;
    }
    return true;
  }

  /**
   * 主路径：run 区间交集法
   * 仅输出与选区相交的 public run 的交集切片；private run 整体跳过；
   * public 换行 run 天然保留，首尾半段按交集切片天然保留。
   */
  function extractAuthorized(doc, anchorPos, focusPos) {
    const interval = normalize(anchorPos, focusPos);
    const start = interval[0];
    const end = interval[1];
    const idx = buildIndex(doc);
    if (start < 0 || end > idx.length) {
      throw new RangeError('选区位置超出文档范围');
    }
    if (start === end) return '';

    let out = '';
    for (let i = 0; i < idx.runs.length; i++) {
      const run = idx.runs[i];
      if (run.end <= start || run.start >= end) continue; // 与选区无交集
      if (run.visibility === 'private') continue;          // 私有节点整体剔除
      const s = Math.max(run.start, start) - run.start;
      const e = Math.min(run.end, end) - run.start;
      const slice = run.text.slice(s, e);
      if (INTERNAL_ID_PATTERN.test(slice)) {
        // 防御性自检：公开 run 中若混入内部编号，拒绝输出而非带出
        throw new Error('公开切片中检出内部编号，拒绝外发: ' + run.id);
      }
      out += slice;
    }
    if (INTERNAL_ID_PATTERN.test(out)) {
      throw new Error('授权剪贴内容含内部编号，拒绝外发');
    }
    if (out.length > end - start) {
      // 防御性自检：输出永远不可能比实际获准选区更长
      throw new Error('授权剪贴长度超过实际选区长度，拒绝外发');
    }
    return out;
  }

  /**
   * 独立参考实现（仅测试使用）：逐码元二分定位归属 run。
   * 与主路径的遍历/切片写法刻意不同，用于交叉验证。
   */
  function referenceExtract(doc, anchorPos, focusPos) {
    const interval = normalize(anchorPos, focusPos);
    const start = interval[0];
    const end = interval[1];
    const idx = buildIndex(doc);
    if (start < 0 || end > idx.length) {
      throw new RangeError('选区位置超出文档范围');
    }

    function ownerOf(pos) {
      let lo = 0;
      let hi = idx.runs.length - 1;
      while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        const r = idx.runs[mid];
        if (pos < r.start) hi = mid - 1;
        else if (pos >= r.end) lo = mid + 1;
        else return r;
      }
      return null;
    }

    const parts = [];
    for (let p = start; p < end; p++) {
      const r = ownerOf(p);
      if (!r || r.visibility !== 'public') continue;
      parts.push(r.text.charAt(p - r.start));
    }
    return parts.join('');
  }

  return {
    INTERNAL_ID_PATTERN: INTERNAL_ID_PATTERN,
    normalize: normalize,
    buildIndex: buildIndex,
    isBoundarySafe: isBoundarySafe,
    extractAuthorized: extractAuthorized,
    referenceExtract: referenceExtract
  };
});
