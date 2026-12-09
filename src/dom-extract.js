/*!
 * DOM 适配层：把合成 run 文档渲染为真实 DOM，并通过 Range/Selection
 * 计算交集后输出授权剪贴文本。
 *
 * DOM 结构与夹具 1:1：每个 run 一个 span（含 data-nid / data-visibility），
 * span 内仅有一个文本节点；段为 div，段间换行是独立的公开 span（含 \n）。
 */
(function (root, factory) {
  const api = factory(typeof self !== 'undefined' ? self : this);
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  } else {
    root.ClipGuardDom = api;
  }
})(typeof self !== 'undefined' ? self : this, function (global) {
  'use strict';

  function renderDocument(container, doc) {
    container.textContent = '';
    const textNodeByRun = {};

    doc.blockRanges.forEach(function (br) {
      const div = global.document.createElement('div');
      div.className = 'cg-block';
      div.dataset.blockId = br.blockId;
      br.runs.forEach(function (run) {
        const span = global.document.createElement('span');
        span.className = 'cg-run cg-' + run.visibility;
        span.dataset.runId = run.id;
        span.dataset.nid = run.nid;
        span.dataset.visibility = run.visibility;
        if (run.kind === 'nl') span.classList.add('cg-nl');
        const tn = global.document.createTextNode(run.text);
        span.appendChild(tn);
        div.appendChild(span);
        textNodeByRun[run.id] = tn;
      });
      container.appendChild(div);
    });
    return textNodeByRun;
  }

  // 把全局码元偏移换算为 (文本节点, 节点内偏移)
  function locateNode(textNodeByRun, doc, pos) {
    const runs = doc.runs;
    for (let i = 0; i < runs.length; i++) {
      const r = runs[i];
      if (pos >= r.start && pos <= r.end) {
        return { node: textNodeByRun[r.id], offset: pos - r.start, run: r };
      }
    }
    throw new RangeError('无法在 DOM 中定位偏移 ' + pos);
  }

  // 反向映射：真实 Range 边界 → 文档全局码元偏移（支持用户任意拖选后的实时区间）
  function rangeGlobalOffsets(textNodeByRun, doc, range) {
    function toGlobal(node, offset) {
      const runId = Object.keys(textNodeByRun).filter(function (id) {
        return textNodeByRun[id] === node;
      })[0];
      if (!runId) throw new Error('Range 边界文本节点不属于本文档 run');
      const run = doc.runs.filter(function (r) { return r.id === runId; })[0];
      return run.start + offset;
    }
    const s = toGlobal(range.startContainer, range.startOffset);
    const e = toGlobal(range.endContainer, range.endOffset);
    return { start: Math.min(s, e), end: Math.max(s, e) };
  }

  function makeRange(textNodeByRun, doc, start, end) {
    const a = locateNode(textNodeByRun, doc, start);
    const b = locateNode(textNodeByRun, doc, end);
    const range = global.document.createRange();
    range.setStart(a.node, a.offset);
    range.setEnd(b.node, b.offset);
    return range;
  }

  // 模拟真实用户选区（支持逆向）
  function selectRange(range, reverse) {
    const sel = global.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
    if (reverse && typeof sel.setBaseAndExtent === 'function') {
      sel.setBaseAndExtent(
        range.endContainer, range.endOffset,
        range.startContainer, range.startOffset
      );
    }
    return sel;
  }

  /**
   * 真实 DOM 提取：遍历 Range 覆盖的文本节点，按节点级偏移求交集。
   * 与 core.js 的纯逻辑实现独立编写，仅共享内部编号常量与防御性校验思路。
   */
  function extractFromRange(range) {
    const container = range.commonAncestorContainer;
    const walkerRoot = container.nodeType === Node.TEXT_NODE
      ? container.parentNode : container;
    const walker = global.document.createTreeWalker(
      walkerRoot, NodeFilter.SHOW_TEXT, null
    );

    let out = '';
    let selectedLength = 0;
    let node = walker.nextNode();

    while (node) {
      const intersects = typeof range.intersectsNode === 'function'
        ? range.intersectsNode(node.parentNode)
        : range.comparePoint(node, 0) <= 0 && range.comparePoint(node, node.length) >= 0;
      if (!intersects) { node = walker.nextNode(); continue; }

      let s = 0;
      let e = node.length;
      if (node === range.startContainer) s = range.startOffset;
      if (node === range.endContainer) e = range.endOffset;
      const slice = node.data.slice(s, e);
      selectedLength += slice.length;

      const vis = node.parentNode.dataset.visibility;
      if (vis !== 'private') {
        if (/nid-\d{4}/.test(slice)) {
          throw new Error('公开切片检出内部编号，拒绝外发');
        }
        out += slice;
      }
      node = walker.nextNode();
    }

    if (/nid-\d{4}/.test(out)) {
      throw new Error('DOM 授权内容含内部编号，拒绝外发');
    }
    if (out.length > selectedLength) {
      throw new Error('DOM 授权内容超过实际选区长度，拒绝外发');
    }
    return { text: out, selectedLength: selectedLength };
  }

  // 读取当前 Selection 对应 Range（逆向选区由 Range 自动归一化）
  function extractCurrentSelection() {
    const sel = global.getSelection();
    if (!sel.rangeCount || sel.isCollapsed) return { text: '', selectedLength: 0 };
    return extractFromRange(sel.getRangeAt(0));
  }

  // 派发真实 copy 事件并接管剪贴板（仅 localhost 合成页面使用）
  function dispatchCopy(win) {
    let payload = null;
    let supported = true;
    let dt;
    try {
      dt = new win.DataTransfer();
      new win.ClipboardEvent('copy', {
        bubbles: true,
        cancelable: true,
        clipboardData: dt
      });
    } catch (e) {
      supported = false;
      dt = null;
    }
    if (!supported) {
      return { payload: null, defaultPrevented: false, supported: false };
    }
    const ev = new win.ClipboardEvent('copy', {
      bubbles: true,
      cancelable: true,
      clipboardData: dt
    });
    const notCancelled = win.document.dispatchEvent(ev);
    // 空串也是合法载荷（折叠选区），以事件是否被接管为准
    payload = dt.getData('text/plain');
    return {
      payload: payload,
      defaultPrevented: !notCancelled,
      supported: true,
      dataTransfer: dt
    };
  }

  return {
    renderDocument: renderDocument,
    locateNode: locateNode,
    rangeGlobalOffsets: rangeGlobalOffsets,
    makeRange: makeRange,
    selectRange: selectRange,
    extractFromRange: extractFromRange,
    extractCurrentSelection: extractCurrentSelection,
    dispatchCopy: dispatchCopy
  };
});
