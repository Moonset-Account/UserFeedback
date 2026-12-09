// 公开片段构建器（纯函数，编辑器页面、Node 测试与浏览器测试共用同一份逻辑）。
//
// 两个必须显式处理的浏览器/HTML 规则：
//   1. 换行规范化：textarea 的值进入 HTML 前，CRLF 与单独 CR 统一为 LF，
//      避免同一段文字因换行形态不同产生不同源码或错误保留。
//   2. 首个换行被吞：HTML 解析器会丢弃 textarea 起始标签后的第一个 LF，
//      因此“首行本来就是空行”的文本必须在源码里额外补一个前导 LF。
//
// 旧底稿防护：绝不使用 outerHTML/innerHTML 克隆编辑区节点——用户编辑只改
// textarea.value（脏值），元素的默认值/源码子节点仍可能是旧底稿，克隆会把
// 底稿序列化进公开片段。这里只信任传入的 value 字符串并重新构建标记。

// 只转义真正必要的字符：& 必须先转，避免二次转义；< 防止 "</textarea" 类
// 内容破坏结构。> 不属于必需转义（HTML 规范），保持字面量以节省字节。
export function escapeTextareaContent(text) {
  return String(text).replace(/&/g, '&amp;').replace(/</g, '&lt;');
}

// 规则 1：把浏览器/系统带来的换行形态统一成规范的 LF。
export function normalizeNewlines(text) {
  return String(text).replace(/\r\n?/g, '\n');
}

// 规则 2：若规范文本以 LF 开头，HTML 源码需要多写一个前导 LF，
// 解析后首个 LF 被吞，textarea.value 才恰好等于原文本。
function leadingNewlinePadding(normalized) {
  return normalized.charCodeAt(0) === 10 ? '\n' : '';
}

// 单个只读框。readonly（而非 disabled）：内容仍可被框选并准确复制。
// 不携带 name/id/on* 等任何编辑态属性，缩小公开片段的数据面。
export function buildReadOnlyBox(value) {
  const normalized = normalizeNewlines(value);
  return (
    '<textarea readonly>' +
    leadingNewlinePadding(normalized) +
    escapeTextareaContent(normalized) +
    '</textarea>'
  );
}

// 完整公开片段：自包含、无外部资源、无脚本、无内联事件、无注释。
// textarea 之间用单个 \n 分隔，使纯文本打开时各框仍可辨认；
// 该 \n 位于闭合标签与下一个起始标签之间，不会进入任何框的值。
export function buildPublicFragment(values) {
  const boxes = values.map(buildReadOnlyBox);
  return (
    '<!doctype html><meta charset="utf-8">' +
    boxes.join('\n') +
    '\n'
  );
}

// 以 UTF-8 编码计算字节体积（Node 与现代浏览器均提供 TextEncoder）。
export function utf8ByteLength(text) {
  return new TextEncoder().encode(text).length;
}
