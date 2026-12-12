/*
 * 复写纸双面盖章 —— 核心交互
 *
 * 关键约束（对应题面）：
 *  1. 正面 #frontEditor 与背面 #backEditor 是两个独立 contenteditable。
 *  2. 点「盖章」在正面当前选区/光标处插入两个字「盖章」；有选区时按浏览器惯例替换选区。
 *  3. 一次盖章必须是浏览器原生撤销栈中的【一个】撤销步，即使选区跨越斜体/粗体两个内联片段。
 *  4. 不实现自造 undo 栈、不拦截 Ctrl/Cmd+Z；撤销/重做完全走浏览器原生编辑命令。
 *
 * 做法：整次盖章只调用一次 document.execCommand('insertHTML' | 'insertText')，
 * 让浏览器自身完成“删除跨片段选区 + 插入印章”并记录为单一 undo 事务。
 */
(function () {
  'use strict';

  var STAMP_TEXT = '盖章';
  var STAMP_HTML =
    '<span class="stamp-mark" data-stamp="stamp" aria-label="印章">' +
    STAMP_TEXT + '</span>';
  var SAMPLE_FRONT_HTML =
    '<em class="frag-italic">甲乙</em><strong class="frag-bold">丙丁</strong>';
  var SAMPLE_BACK_HTML = '戊己';

  var frontEditor = document.getElementById('frontEditor');
  var backEditor = document.getElementById('backEditor');
  var stampBtn = document.getElementById('stampBtn');
  var undoBtn = document.getElementById('undoBtn');
  var redoBtn = document.getElementById('redoBtn');
  var resetBtn = document.getElementById('resetSampleBtn');
  var readout = document.getElementById('selectionReadout');
  var statusLine = document.getElementById('statusLine');
  var frontMeta = document.getElementById('frontMeta');
  var backMeta = document.getElementById('backMeta');

  // 每个编辑器最近一次位于其内部的 Range 克隆，用于按钮点击/程序化调用时恢复选区。
  var savedRange = { front: null, back: null };

  /* ---------------- 基础工具 ---------------- */

  function getEditor(side) {
    return side === 'back' ? backEditor : frontEditor;
  }

  function rangeInsideEditor(range, editor) {
    return !!range &&
      editor.contains(range.startContainer) &&
      editor.contains(range.endContainer);
  }

  function getLiveRange(editor) {
    var sel = window.getSelection();
    if (!sel || sel.rangeCount === 0) return null;
    var range = sel.getRangeAt(0);
    return rangeInsideEditor(range, editor) ? range : null;
  }

  function setStatus(message) {
    if (statusLine) statusLine.textContent = message;
  }

  function updateMeta() {
    frontMeta.textContent = '正面文本长度 ' + frontEditor.textContent.length + ' 字';
    backMeta.textContent = '背面文本长度 ' + backEditor.textContent.length + ' 字';
  }

  function textNodes(editor) {
    var walker = document.createTreeWalker(editor, NodeFilter.SHOW_TEXT, null);
    var nodes = [];
    var node;
    while ((node = walker.nextNode())) nodes.push(node);
    return nodes;
  }

  function fragmentName(node) {
    var el = node.nodeType === Node.ELEMENT_NODE ? node : node.parentElement;
    if (!el) return '普通文本';
    var frag = el.closest ? el.closest('em, strong, .frag-italic, .frag-bold, .stamp-mark') : null;
    if (!frag) return '普通文本';
    if (frag.tagName === 'EM' || frag.classList.contains('frag-italic')) return '斜体片段';
    if (frag.tagName === 'STRONG' || frag.classList.contains('frag-bold')) return '粗体片段';
    if (frag.classList.contains('stamp-mark')) return '印章片段';
    return '内联片段';
  }

  /* ---------------- 选区可读化（仅展示，不改 DOM） ---------------- */

  function updateReadout() {
    var range = getLiveRange(frontEditor) || savedRange.front;
    if (!range || !rangeInsideEditor(range, frontEditor)) {
      readout.dataset.crossing = 'false';
      readout.dataset.selectedText = '';
      readout.textContent = '当前正面选区：无（盖章将落到正面起始光标）';
      return;
    }
    var text = range.toString();
    var startFrag = fragmentName(range.startContainer);
    var endFrag = fragmentName(range.endContainer);
    var crossing = text.length > 0 && startFrag !== endFrag &&
      (startFrag === '斜体片段' || startFrag === '粗体片段' ||
       endFrag === '斜体片段' || endFrag === '粗体片段');

    readout.dataset.selectedText = text;
    readout.dataset.crossing = crossing ? 'true' : 'false';

    if (text.length > 0) {
      var detail = crossing
        ? '跨内联片段：' + startFrag + ' → ' + endFrag
        : '位于' + startFrag;
      readout.textContent = '正面选区：“' + text + '”（' + text.length + ' 字） · ' + detail;
    } else {
      readout.textContent = '正面折叠光标：' + fragmentName(range.startContainer) + ' 内';
    }
  }

  function rememberSelection() {
    ['front', 'back'].forEach(function (side) {
      var editor = getEditor(side);
      var range = getLiveRange(editor);
      if (range) savedRange[side] = range.cloneRange();
    });
    updateReadout();
  }

  /* ---------------- 测试/辅助用的确定性选区 API ---------------- */

  function applyRange(side, range) {
    var editor = getEditor(side);
    editor.focus();
    var sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
    savedRange[side] = range.cloneRange();
    rememberSelection();
    return range.toString();
  }

  /**
   * 在指定面内选中子串 sub；即使 sub 跨越多个文本节点/内联片段（如「乙丙」）也正确。
   * 返回实际选中的文本；找不到返回 null。
   */
  function selectSubstring(side, sub) {
    var editor = getEditor(side);
    if (!sub) return null;
    var nodes = textNodes(editor);
    var chars = [];   // 每个字符 -> { node, offset }
    var flattened = '';
    nodes.forEach(function (tn) {
      var value = tn.nodeValue;
      for (var i = 0; i < value.length; i++) {
        chars.push({ node: tn, offset: i });
        flattened += value.charAt(i);
      }
    });
    var index = flattened.indexOf(sub);
    if (index === -1) return null;
    var startInfo = chars[index];
    var endInfo = chars[index + sub.length - 1];
    var range = document.createRange();
    range.setStart(startInfo.node, startInfo.offset);
    range.setEnd(endInfo.node, endInfo.offset + 1);
    return applyRange(side, range);
  }

  /** 折叠光标定位到某字符之前(before)/之后(after)；occurrence 为第几次出现（从 0 开始）。 */
  function collapseAtCharacter(side, ch, position, occurrence) {
    var editor = getEditor(side);
    occurrence = occurrence || 0;
    var nodes = textNodes(editor);
    var seen = 0;
    for (var n = 0; n < nodes.length; n++) {
      var value = nodes[n].nodeValue;
      var from = 0;
      var at;
      while ((at = value.indexOf(ch, from)) !== -1) {
        if (seen === occurrence) {
          var offset = position === 'after' ? at + 1 : at;
          var range = document.createRange();
          range.setStart(nodes[n], offset);
          range.collapse(true);
          applyRange(side, range);
          return true;
        }
        seen++;
        from = at + 1;
      }
    }
    return false;
  }

  function selectAll(side) {
    var editor = getEditor(side);
    var range = document.createRange();
    range.selectNodeContents(editor);
    return applyRange(side, range);
  }

  function defaultCaretRange() {
    var range = document.createRange();
    var first = textNodes(frontEditor)[0];
    if (first) {
      range.setStart(first, 0);
      range.collapse(true);
    } else {
      range.selectNodeContents(frontEditor);
      range.collapse(true);
    }
    return range;
  }

  /* ---------------- 核心：一次盖章 = 一个原生撤销步 ---------------- */

  function stampFront() {
    var range = getLiveRange(frontEditor) || savedRange.front;
    if (!range || !rangeInsideEditor(range, frontEditor)) {
      range = defaultCaretRange();
    }
    // 克隆保存的 Range 可能因重置/大文档替换而失连，做一次有效性兜底。
    if (!frontEditor.contains(range.startContainer) ||
        !frontEditor.contains(range.endContainer)) {
      range = defaultCaretRange();
    }

    frontEditor.focus();
    var sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);

    var startedAt = (window.performance && performance.now) ? performance.now() : 0;
    var ok = false;
    try {
      // 单次原生编辑命令：跨片段选区的删除与印章插入在同一 undo 事务内。
      ok = document.execCommand('insertHTML', false, STAMP_HTML);
    } catch (err) {
      ok = false;
    }
    if (!ok) {
      try {
        ok = document.execCommand('insertText', false, STAMP_TEXT);
      } catch (err2) {
        ok = false;
      }
    }
    var elapsed = (window.performance && performance.now) ? performance.now() - startedAt : -1;

    updateMeta();
    rememberSelection();

    if (ok) {
      setStatus('盖章完成：整枚「' + STAMP_TEXT +
        '」已作为【一个】原生撤销步插入（本次命令耗时 ' + elapsed.toFixed(2) + ' ms）。' +
        '按一次 Ctrl/⌘+Z 即可整体还原。');
    } else {
      setStatus('盖章失败：当前浏览器未接受原生编辑命令（execCommand 被禁用？）。');
    }
    return { ok: ok, ms: elapsed, frontText: frontEditor.textContent };
  }

  function nativeUndo() {
    var ok = document.execCommand('undo');
    updateMeta();
    rememberSelection();
    setStatus('已执行一次浏览器原生撤销（应恰好回退最近一次盖章或此前输入）。');
    return ok;
  }

  function nativeRedo() {
    var ok = document.execCommand('redo');
    updateMeta();
    rememberSelection();
    setStatus('已执行浏览器原生重做，盖章恢复到原位置。');
    return ok;
  }

  /* ---------------- 样例重置 / 性能大文档 ---------------- */

  function resetSample() {
    frontEditor.innerHTML = SAMPLE_FRONT_HTML;
    backEditor.innerHTML = SAMPLE_BACK_HTML;
    savedRange.front = null;
    savedRange.back = null;
    updateMeta();
    // 直接给出题面输入：跨斜体/粗体边界的「乙丙」选区。
    selectSubstring('front', '乙丙');
    setStatus('已重置为题面样例：正面选中跨斜体/粗体片段的「乙丙」，背面为独立的「戊己」。');
    return getState();
  }

  /** 生成题面样例 + pairs 组相邻斜体/粗体片段的大文档，供性能测试。 */
  function loadLargeDocument(pairs) {
    pairs = pairs || 1000;
    var chars = ['春', '夏', '秋', '冬', '山', '水', '风', '云', '花', '月'];
    var parts = [SAMPLE_FRONT_HTML];
    for (var i = 0; i < pairs; i++) {
      var a = chars[i % chars.length];
      var b = chars[(i + 3) % chars.length];
      parts.push('<em class="frag-italic">' + a + '甲</em>' +
                 '<strong class="frag-bold">' + b + '丁</strong>');
    }
    frontEditor.innerHTML = parts.join('');
    savedRange.front = null;
    updateMeta();
    return {
      pairs: pairs,
      inlineFragments: frontEditor.querySelectorAll('em, strong').length,
      textLength: frontEditor.textContent.length
    };
  }

  function getState() {
    return {
      frontText: frontEditor.textContent,
      backText: backEditor.textContent,
      frontHTML: frontEditor.innerHTML,
      backHTML: backEditor.innerHTML,
      frontLength: frontEditor.textContent.length,
      backLength: backEditor.textContent.length
    };
  }

  /* ---------------- 事件绑定 ---------------- */

  // 关键：阻止工具栏按钮抢走 contenteditable 的焦点与选区（真实鼠标点击路径）。
  Array.prototype.forEach.call(
    [stampBtn, undoBtn, redoBtn, resetBtn],
    function (btn) {
      btn.addEventListener('mousedown', function (event) {
        event.preventDefault();
      });
    }
  );

  stampBtn.addEventListener('click', stampFront);
  undoBtn.addEventListener('click', nativeUndo);
  redoBtn.addEventListener('click', nativeRedo);
  resetBtn.addEventListener('click', resetSample);

  frontEditor.addEventListener('input', updateMeta);
  backEditor.addEventListener('input', updateMeta);
  document.addEventListener('selectionchange', rememberSelection);

  // 不拦截 Ctrl/Cmd+Z / Ctrl+Shift+Z：保持浏览器原生撤销/重做行为。

  /* ---------------- 初始化与测试 API ---------------- */

  updateMeta();
  resetSample();

  // 暴露稳定的程序化接口，供 tests/ 下的真实浏览器测试与人工控制台核验使用。
  window.CarbonCopy = {
    VERSION: '1.0.0',
    STAMP_TEXT: STAMP_TEXT,
    SAMPLE_FRONT_HTML: SAMPLE_FRONT_HTML,
    resetSample: resetSample,
    loadLargeDocument: loadLargeDocument,
    getState: getState,
    selectSubstring: selectSubstring,
    selectAll: selectAll,
    collapseAtCharacter: collapseAtCharacter,
    stamp: stampFront,
    stampFront: stampFront,
    undo: nativeUndo,
    redo: nativeRedo,
    textNodes: function (side) {
      return textNodes(getEditor(side)).map(function (n) { return n.nodeValue; });
    }
  };
})();
