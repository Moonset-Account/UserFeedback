// src/xml-lite.js
// 最小、确定性的 XML 子集解析器，仅用于本任务随题合成的 MathML 样例。
// 不依赖 DOM / 第三方包：同一份解析逻辑同时运行在 Node 测试与浏览器中。
// 支持：XML 声明、DOCTYPE、注释、CDATA、带属性元素、自闭合、实体引用。
// 不支持：命名空间展开（标签名按原样保留，如 mfrac）、处理指令（除声明外跳过）。

export class XmlParseError extends Error {
  constructor(message, position) {
    super(`XML 解析失败（偏移 ${position}）：${message}`);
    this.name = 'XmlParseError';
    this.position = position;
  }
}

const ENTITIES = {
  amp: '&',
  lt: '<',
  gt: '>',
  quot: '"',
  apos: "'",
};

export function decodeEntities(text) {
  return text.replace(/&(#x[0-9a-fA-F]+|#\d+|[a-zA-Z][a-zA-Z0-9]*);/g, (whole, body) => {
    if (body[0] === '#') {
      const code = body[1] === 'x' || body[1] === 'X'
        ? parseInt(body.slice(2), 16)
        : parseInt(body.slice(1), 10);
      if (Number.isFinite(code) && code >= 0) {
        try { return String.fromCodePoint(code); } catch { return whole; }
      }
      return whole;
    }
    return Object.prototype.hasOwnProperty.call(ENTITIES, body) ? ENTITIES[body] : whole;
  });
}

function isNameStart(ch) {
  return /[A-Za-z_:]/.test(ch);
}
function isNameChar(ch) {
  return /[A-Za-z0-9_:.-]/.test(ch);
}

/**
 * @typedef {Object} XmlNode
 * @property {'element'|'text'|'document'} type
 * @property {string} [tag]
 * @property {Record<string,string>} [attrs]
 * @property {XmlNode[]} [children]
 * @property {string} [text]
 */

/**
 * 解析 XML 字符串为节点树。根节点 type='document'，其 children[0] 为根元素。
 * @param {string} xml
 * @returns {XmlNode}
 */
export function parseXml(xml) {
  if (typeof xml !== 'string' || xml.length === 0) {
    throw new XmlParseError('输入为空或不是字符串', 0);
  }
  let i = 0;
  const n = xml.length;

  const documentNode = { type: 'document', children: [] };
  const stack = [documentNode];

  function peek(offset = 0) { return xml[i + offset]; }
  function startsWith(token) { return xml.startsWith(token, i); }

  function skipWhitespace() {
    while (i < n && /\s/.test(xml[i])) i += 1;
  }

  function parseComment() {
    const end = xml.indexOf('-->', i + 4);
    if (end === -1) throw new XmlParseError('注释未闭合', i);
    i = end + 3;
  }

  function parseProcessingInstruction() {
    const end = xml.indexOf('?>', i + 2);
    if (end === -1) throw new XmlParseError('处理指令未闭合', i);
    i = end + 2;
  }

  function parseDoctype() {
    // DOCTYPE 可能含 [] 子集，简单按括号深度找到结束的 '>'。
    let depth = 0;
    let j = i + 9; // '<!DOCTYPE'
    for (; j < n; j += 1) {
      const ch = xml[j];
      if (ch === '[') depth += 1;
      else if (ch === ']') depth -= 1;
      else if (ch === '>' && depth === 0) { j += 1; break; }
    }
    if (j > n) throw new XmlParseError('DOCTYPE 未闭合', i);
    i = j;
  }

  function parseCdata() {
    // 调用时 i 指向 '!'，'![CDATA[' 长度为 8，内容从 i+8 开始。
    const end = xml.indexOf(']]>', i + 8);
    if (end === -1) throw new XmlParseError('CDATA 段未闭合', i);
    const text = xml.slice(i + 8, end);
    const parent = stack[stack.length - 1];
    parent.children.push({ type: 'text', text });
    i = end + 3;
  }

  function parseText() {
    const nextLt = xml.indexOf('<', i);
    const end = nextLt === -1 ? n : nextLt;
    const raw = xml.slice(i, end);
    if (raw.length > 0) {
      const parent = stack[stack.length - 1];
      // 合并相邻文本节点，便于 textContent 取值。
      const last = parent.children[parent.children.length - 1];
      const decoded = decodeEntities(raw);
      if (last && last.type === 'text') last.text += decoded;
      else parent.children.push({ type: 'text', text: decoded });
    }
    i = end;
  }

  function parseAttributes() {
    const attrs = {};
    skipWhitespace();
    while (i < n && isNameStart(xml[i])) {
      const nameStart = i;
      while (i < n && isNameChar(xml[i])) i += 1;
      const name = xml.slice(nameStart, i);
      skipWhitespace();
      if (xml[i] !== '=') {
        throw new XmlParseError(`属性 ${name} 后缺少 '='`, i);
      }
      i += 1; // '='
      skipWhitespace();
      const quote = xml[i];
      if (quote !== '"' && quote !== "'") {
        throw new XmlParseError(`属性 ${name} 的值缺少引号`, i);
      }
      i += 1;
      const valueStart = i;
      while (i < n && xml[i] !== quote) i += 1;
      if (i >= n) throw new XmlParseError(`属性 ${name} 的引号未闭合`, valueStart);
      const rawValue = xml.slice(valueStart, i);
      attrs[name] = decodeEntities(rawValue);
      i += 1; // 结束引号
      skipWhitespace();
    }
    return attrs;
  }

  function parseOpenTag() {
    // 调用时 xml[i] === '<'
    i += 1;
    if (startsWith('!--')) { parseComment(); return; }
    if (startsWith('?')) { parseProcessingInstruction(); return; }
    if (xml.startsWith('!DOCTYPE', i) || xml.startsWith('!doctype', i)) { parseDoctype(); return; }
    if (startsWith('![CDATA[')) { parseCdata(); return; }
    if (xml[i] === '/') {
      // 闭合标签在主循环中处理，这里不应进入。
      throw new XmlParseError('意外的闭合标签', i);
    }
    if (!isNameStart(xml[i] || '')) {
      throw new XmlParseError(`非法标签起始字符 ${JSON.stringify(xml[i])}`, i);
    }
    const tagStart = i;
    while (i < n && isNameChar(xml[i])) i += 1;
    const tag = xml.slice(tagStart, i);
    const attrs = parseAttributes();
    let selfClosing = false;
    if (xml[i] === '/') { selfClosing = true; i += 1; }
    if (xml[i] !== '>') {
      throw new XmlParseError(`标签 <${tag}> 缺少结束 '>'`, i);
    }
    i += 1;
    const element = { type: 'element', tag, attrs, children: [] };
    const parent = stack[stack.length - 1];
    parent.children.push(element);
    if (!selfClosing) stack.push(element);
  }

  function parseCloseTag() {
    i += 1; // '<'
    if (xml[i] !== '/') throw new XmlParseError('闭合标签格式错误', i);
    i += 1;
    const nameStart = i;
    while (i < n && isNameChar(xml[i])) i += 1;
    const tag = xml.slice(nameStart, i);
    skipWhitespace();
    if (xml[i] !== '>') throw new XmlParseError(`闭合标签 </${tag}> 缺少 '>'`, i);
    i += 1;
    const top = stack[stack.length - 1];
    if (!top || top.type === 'document') {
      throw new XmlParseError(`多余的闭合标签 </${tag}>`, i);
    }
    if (top.tag !== tag) {
      throw new XmlParseError(`标签不匹配：期望 </${top.tag}>，实际 </${tag}>`, i);
    }
    stack.pop();
  }

  while (i < n) {
    if (xml[i] === '<') {
      if (xml[i + 1] === '/') parseCloseTag();
      else parseOpenTag();
    } else {
      parseText();
    }
  }

  if (stack.length !== 1 || stack[0] !== documentNode) {
    const unclosed = stack[stack.length - 1];
    throw new XmlParseError(`标签 <${unclosed.tag || '?'}> 未闭合`, n);
  }
  return documentNode;
}

/** 在子树中按标签名深度优先查找第一个元素（document 根节点也会递归）。 */
export function findFirst(node, tag) {
  if (!node) return null;
  if (node.type === 'element' && node.tag === tag) return node;
  for (const child of node.children || []) {
    const hit = findFirst(child, tag);
    if (hit) return hit;
  }
  return null;
}

/** 在子树中按标签名收集全部元素（深度优先，文档顺序；document 根节点也会递归）。 */
export function findAll(node, tag, out = []) {
  if (!node) return out;
  if (node.type === 'element' && node.tag === tag) out.push(node);
  for (const child of node.children || []) findAll(child, tag, out);
  return out;
}

/** 元素的拼接文本（含后代文本），已解码实体。 */
export function textContent(node) {
  if (!node) return '';
  if (node.type === 'text') return node.text || '';
  return (node.children || []).map(textContent).join('');
}

/** 取元素自身直接文本与后代文本并去除首尾空白。 */
export function trimmedText(node) {
  return textContent(node).replace(/\s+/g, ' ').trim();
}

export function getAttr(node, name, fallback = '') {
  if (!node || node.type !== 'element' || !node.attrs) return fallback;
  return Object.prototype.hasOwnProperty.call(node.attrs, name) ? node.attrs[name] : fallback;
}

/** HTML/XML 文本转义（用于生成输出源码）。 */
export function escapeText(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

/** 属性值转义（双引号上下文）。 */
export function escapeAttr(value) {
  return escapeText(value).replace(/"/g, '&quot;');
}
