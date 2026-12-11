// 字幕正文内联标记的安全渲染：
// 只允许 <i>/<em>（斜体）与 <b>/<strong>（加粗），其余标签一律转义为字面文本。
// 题面要求斜体“原样保留”：导出 VTT 时保留原始 <i> 标记；播放器渲染为真正的斜体。

const ALLOWED_TAGS = new Set(['i', 'em', 'b', 'strong']);
const TAG_SHAPE = /^<\/?\s*([a-zA-Z][a-zA-Z0-9]*)\s*>$/;
const TAG_SCAN = /<\/?[a-zA-Z][^>]*>/g;

export function escapeHtml(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

// 返回可安全注入 innerHTML 的字符串；允许的标记保持为真实标签。
export function renderInlineHtml(text) {
  const src = String(text ?? '');
  let out = '';
  let last = 0;
  TAG_SCAN.lastIndex = 0;
  let match;
  while ((match = TAG_SCAN.exec(src)) !== null) {
    out += escapeHtml(src.slice(last, match.index));
    const rawTag = match[0];
    const shape = TAG_SHAPE.exec(rawTag);
    const name = shape ? shape[1].toLowerCase() : null;
    if (name && ALLOWED_TAGS.has(name)) {
      const closing = /^<\s*\//.test(rawTag);
      out += `<${closing ? '/' : ''}${name}>`;
    } else {
      out += escapeHtml(rawTag);
    }
    last = TAG_SCAN.lastIndex;
  }
  out += escapeHtml(src.slice(last));
  return out;
}

// 判断原文是否包含斜体标记（测试与 UI 徽标用）。
export function hasItalicMarkup(text) {
  return /<\s*(?:i|em)\b[^>]*>[\s\S]*?<\s*\/\s*(?:i|em)\s*>/i.test(String(text ?? ''));
}
