// highlighter.js
// 按码点切分的安全高亮：不会切断补充平面字符的代理对；输出经 HTML 转义。

import { codePointsOf } from './unicode.js';

export function escapeHtml(text) {
  return String(text)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

// 返回分段数组：[{ text, marked }]，按码点划分，marked 段即诊断区间。
// length === 0 时在 column 处产生一个空的 marked 段（插入点/脱字符语义）。
export function buildSegments(line, column, length) {
  const cps = codePointsOf(line);
  if (!Number.isInteger(column) || column < 0 || column > cps.length) {
    throw new RangeError(`高亮起始列 ${column} 非法（该行码点长度 ${cps.length}）`);
  }
  if (!Number.isInteger(length) || length < 0 || column + length > cps.length) {
    throw new RangeError(`高亮区间 [${column}, ${column + length}) 非法`);
  }
  const end = column + length;
  const segments = [];
  const push = (text, marked) => {
    if (text.length > 0) segments.push({ text, marked });
  };
  push(cps.slice(0, column).join(''), false);
  const markedText = cps.slice(column, end).join('');
  if (length === 0) {
    segments.push({ text: '', marked: true }); // 空插入点
  } else {
    push(markedText, true);
  }
  push(cps.slice(end).join(''), false);
  return segments;
}

export function renderLineHtml(line, location) {
  const segments = buildSegments(line, location.column, location.length);
  return segments
    .map((seg) => {
      const safe = escapeHtml(seg.text);
      if (!seg.marked) return safe;
      const cls = location.length === 0 ? 'mark mark-caret' : 'mark';
      // 零宽度插入点用带数据属性的空 mark，便于 CSS 画出脱字符。
      return `<mark class="${cls}" data-side="${escapeHtml(location.side)}"${
        location.length === 0 ? ' data-caret="1"' : ''
      }>${safe}</mark>`;
    })
    .join('');
}
