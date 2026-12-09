// 字素簇切分：优先使用 Intl.Segmenter（现代浏览器与 Node 均内置，无需联网）。
// 兜底正则只在极端老环境下使用，覆盖本题涉及的组合记号、emoji modifier、
// 国旗 regional indicator 对与 ZWJ 序列。

// 兜底：CRLF / 国旗对 / emoji(+肤色修饰) 的 ZWJ 链 / 普通字符 + 扩展记号链
// 注：JS 正则的 \p{} 不支持 Emoji_Modifier 这类二进制属性，肤色修饰用显式码位区间。
const EMOJI_MODIFIER = '[\\u{1F3FB}-\\u{1F3FF}]';
const REGIONAL = '[\\u{1F1E6}-\\u{1F1FF}]';
const PICTO = '\\p{Extended_Pictographic}';
const FALLBACK_RE = new RegExp(
  '\\r\\n|[\\r\\n]|' +
  `${REGIONAL}{2}|` +
  `(?:${PICTO}(?:${EMOJI_MODIFIER})?)(?:\\u200d${PICTO}(?:${EMOJI_MODIFIER})?)*|` +
  '(?:[^\\p{Control}](?:\\p{Extend}|\\p{SpacingMark})*)',
  'gu',
);

let segmenter = null;
if (typeof Intl !== 'undefined' && typeof Intl.Segmenter === 'function') {
  segmenter = new Intl.Segmenter('en', { granularity: 'grapheme' });
}

/**
 * 把字符串切成完整字素簇数组。
 * @param {string} str
 * @returns {string[]}
 */
export function segmentGraphemes(str) {
  if (typeof str !== 'string' || str.length === 0) return [];
  if (segmenter) {
    const out = [];
    for (const seg of segmenter.segment(str)) out.push(seg.segment);
    return out;
  }
  return str.match(FALLBACK_RE) ?? [];
}
