/*!
 * 朴素“整段复制”基线（对照实现，演示未做数据最小化的缺陷）：
 * 把选区外扩到所属段的完整边界再复制。
 * 缺陷 1：首尾半段被整体带出（超额 = headPad + tailPad）；
 * 缺陷 2：私有 run 的文本与内部编号 nid-xxxx 一并进入剪贴板。
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  } else {
    root.ClipGuardNaive = api;
  }
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  function locateBlock(blockRanges, pos, docLength) {
    for (let i = 0; i < blockRanges.length; i++) {
      const br = blockRanges[i];
      if (pos >= br.start && pos < br.end) return i;
    }
    // 末尾位置（含末段 end）归入最后一段
    if (pos === docLength) return blockRanges.length - 1;
    return -1;
  }

  function naiveBlockCopy(doc, anchorPos, focusPos) {
    const start = Math.min(anchorPos, focusPos);
    const end = Math.max(anchorPos, focusPos);
    if (start === end) return ''; // 折叠选区无内容
    const first = locateBlock(doc.blockRanges, start, doc.length);
    const last = locateBlock(doc.blockRanges, end - 1, doc.length);
    if (first < 0 || last < 0) return '';
    const from = doc.blockRanges[first].start;
    const stop = doc.blockRanges[last].end;
    return doc.fullText.slice(from, stop);
  }

  return { naiveBlockCopy: naiveBlockCopy, locateBlock: locateBlock };
});
