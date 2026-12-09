/*
 * 定宽记录 5 列窗口外发核心逻辑（纯本地，无网络、无依赖）。
 *
 * 规则（题面）：
 *  - 制表位每 4 个显示列一个；先把制表符展开为空格，再裁窗口，
 *    因此窗口可能从制表符占的空白中间开始或结束。
 *  - 每行只外发连续 5 个显示列；起点从零计，可取第 2 至第 5 列。
 *  - 展开后不足窗口的行用空格补齐，保证复制出来恰好 5 列（含两端空白）。
 *  - 只做必要的 HTML 转义：& -> &amp;，< -> &lt;。
 *  - 公开文件 = 一对 pre 标签 + 各行所选文字（转义后）+ 行间换行，无其它字节。
 *
 * 假设：一个字符占一个显示列（合成样例为 ASCII；对非 BMP 字符按码点处理）。
 */
(function (root, factory) {
  const api = factory();
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (root) root.RecordExporter = api;
})(typeof self !== 'undefined' ? self : globalThis, function () {
  'use strict';

  const TAB_STOP = 4;
  const WINDOW_WIDTH = 5;
  const MIN_START = 2;
  const MAX_START = 5;
  const PRE_OPEN = '<pre>';
  const PRE_CLOSE = '</pre>';

  function validateStart(start) {
    if (!Number.isInteger(start) || start < MIN_START || start > MAX_START) {
      throw new RangeError('起点列必须是 [2,5] 内的整数，收到: ' + start);
    }
  }

  // 把一行中的制表符展开为空格，返回展开后的字符串。
  function expandTabs(line, tabStop) {
    const stop = tabStop || TAB_STOP;
    let col = 0;
    let out = '';
    for (const ch of String(line)) {
      if (ch === '\t') {
        const spaces = stop - (col % stop);
        out += ' '.repeat(spaces);
        col += spaces;
      } else {
        out += ch;
        col += 1;
      }
    }
    return out;
  }

  // 返回一行中每个制表符展开后占据的显示列区间 [a, b)（半开），供测试核验
  // “窗口从制表符空白中间开始或结束”。
  function tabSpans(line, tabStop) {
    const stop = tabStop || TAB_STOP;
    const spans = [];
    let col = 0;
    for (const ch of String(line)) {
      if (ch === '\t') {
        const spaces = stop - (col % stop);
        spans.push([col, col + spaces]);
        col += spaces;
      } else {
        col += 1;
      }
    }
    return spans;
  }

  // 从已展开的一行裁出 [start, start+width) 的窗口，不足 width 用空格补齐。
  function sliceWindow(expandedLine, start, width) {
    validateStart(start);
    const w = width || WINDOW_WIDTH;
    const chars = Array.from(expandedLine).slice(start, start + w);
    while (chars.length < w) chars.push(' ');
    return chars.join('');
  }

  // 必要的 HTML 转义：仅 & 和 <。
  function escapeHtml(text) {
    return String(text).replace(/&/g, '&amp;').replace(/</g, '&lt;');
  }

  function unescapeHtml(text) {
    return String(text).replace(/&lt;/g, '<').replace(/&amp;/g, '&');
  }

  // 统一换行符；文件末尾的单个换行不算额外一行，中间的空白行保留。
  function splitLines(text) {
    const norm = String(text).replace(/\r\n?/g, '\n');
    const lines = norm.split('\n');
    if (lines.length > 1 && lines[lines.length - 1] === '') lines.pop();
    return lines;
  }

  function cutWindows(lines, start) {
    validateStart(start);
    return lines.map((line) => sliceWindow(expandTabs(line), start, WINDOW_WIDTH));
  }

  function buildHtml(windows) {
    return PRE_OPEN + windows.map(escapeHtml).join('\n') + PRE_CLOSE;
  }

  function byteLength(s) {
    return new TextEncoder().encode(s).length;
  }

  // 题面字节预算：一对 pre 标签 + 各行转义后文字 + 行间换行。
  function byteBudget(windows) {
    let bytes = byteLength(PRE_OPEN) + byteLength(PRE_CLOSE);
    windows.forEach((w, i) => {
      bytes += byteLength(escapeHtml(w));
      if (i > 0) bytes += 1; // 行间换行
    });
    return bytes;
  }

  function exportRecord(text, start) {
    const lines = splitLines(text);
    const windows = cutWindows(lines, start);
    const html = buildHtml(windows);
    return {
      start,
      lineCount: lines.length,
      windows,
      html,
      bytes: byteLength(html),
      budget: byteBudget(windows),
    };
  }

  return {
    TAB_STOP,
    WINDOW_WIDTH,
    MIN_START,
    MAX_START,
    PRE_OPEN,
    PRE_CLOSE,
    validateStart,
    expandTabs,
    tabSpans,
    sliceWindow,
    escapeHtml,
    unescapeHtml,
    splitLines,
    cutWindows,
    buildHtml,
    byteLength,
    byteBudget,
    exportRecord,
  };
});
