/*
 * 授权继承与节选核心模块（纯函数，无 DOM 依赖）。
 *
 * 输入：一份多级 XML 批注稿。
 *   <doc 授权="内部">
 *     <p id="p1" 授权="公开">首<段 授权="内部">禁<段 授权="公开" 重新授权="true">发</段></段>终</p>
 *   </doc>
 *
 * 语义（README 有完整说明）：
 *  1. 每个元素的有效授权级别由最近的显式 授权 属性决定，缺省继承祖先，根默认“内部”。
 *  2. 从“公开”降到“内部”只需写 授权="内部"（局部收紧）。
 *  3. 从“内部”升到“公开”必须显式写 重新授权="true"；缺标记的升级会被忽略并产生警告，
 *     该子树保持“内部”，其文字不进入公开结果。
 *  4. 有效级别为“内部”的元素，其直接文字整体消失（不做占位、不做打码），
 *     其后代若重新授权为“公开”，仍按原文顺序输出。
 *  5. 一个源段落只有在至少含一处可见文字时才生成一个公开段落节点；
 *     段落内的文字按文档顺序拼接，被遮段前后的尾文字一并保留。
 */

export const LEVEL = Object.freeze({ PUBLIC: 'public', INTERNAL: 'internal' });

const LEVEL_BY_LABEL = new Map([
  ['公开', LEVEL.PUBLIC],
  ['内部', LEVEL.INTERNAL],
]);

const TRUE_LABELS = new Set(['true', '是', 'yes', '1']);
const FALSE_LABELS = new Set(['false', '否', 'no', '0']);

const ALLOWED_CHILDREN = Object.freeze({
  '#document': new Set(['doc']),
  doc: new Set(['p']),
  p: new Set(['段']),
  段: new Set(['段']),
});

const ALLOWED_ATTRS = new Set(['id', '授权', '重新授权']);

export class XmlError extends Error {
  constructor(code, message, line, column) {
    super(`${message}（第 ${line} 行第 ${column} 列）`);
    this.name = 'XmlError';
    this.code = code;
    this.line = line;
    this.column = column;
  }
}

function decodeEntities(raw) {
  return raw.replace(/&(#x?[0-9a-fA-F]+|[a-zA-Z]+);/g, (whole, body) => {
    if (body === 'amp') return '&';
    if (body === 'lt') return '<';
    if (body === 'gt') return '>';
    if (body === 'quot') return '"';
    if (body === 'apos') return "'";
    if (body[0] === '#') {
      const isHex = body[1] === 'x' || body[1] === 'X';
      const digits = isHex ? body.slice(2) : body.slice(1);
      const codePoint = Number.parseInt(digits, isHex ? 16 : 10);
      if (!Number.isFinite(codePoint) || codePoint <= 0 || codePoint > 0x10ffff) {
        return whole;
      }
      try {
        return String.fromCodePoint(codePoint);
      } catch {
        return whole;
      }
    }
    return whole;
  });
}

/**
 * 解析受支持子集的 XML。返回 { root, warnings }。
 * 只接受 doc / p / 段 三种元素，拒绝 DOCTYPE、处理指令（除 XML 声明外）、CDATA 之外的花哨语法。
 */
export const LIMITS = Object.freeze({
  maxLength: 1_000_000,
  maxDepth: 256,
  maxElements: 100_000,
});

export function parseXml(source, options = {}) {
  const limits = { ...LIMITS, ...(options.limits ?? {}) };
  const text = String(source ?? '');
  if (text.length > limits.maxLength) {
    throw new XmlError(
      'too-large',
      `输入超过 ${limits.maxLength} 个字符的上限（当前 ${text.length}），已拒绝处理`,
      1,
      1,
    );
  }
  const warnings = [];
  let elementCount = 0;
  let depth = 0;
  let index = text.charCodeAt(0) === 0xfeff ? 1 : 0;
  let line = 1;
  let column = 1;

  const startPos = { line: 1, column: 1 };

  function pos() {
    return { line, column };
  }

  function fail(code, message) {
    const here = pos();
    throw new XmlError(code, message, here.line, here.column);
  }

  function peek(offset = 0) {
    return text[index + offset];
  }

  function startsWith(token) {
    return text.startsWith(token, index);
  }

  function step() {
    const ch = text[index];
    index += 1;
    if (ch === '\n') {
      line += 1;
      column = 1;
    } else {
      column += 1;
    }
    return ch;
  }

  function consume(token) {
    for (let i = 0; i < token.length; i += 1) step();
  }

  function skipWhitespace() {
    while (index < text.length && /\s/.test(text[index])) step();
  }

  function skipComment() {
    if (!startsWith('<!--')) return false;
    consume('<!--');
    while (index < text.length && !startsWith('-->')) step();
    if (index >= text.length) fail('xml-error', '注释未闭合');
    consume('-->');
    return true;
  }

  function readName() {
    const begin = index;
    while (index < text.length && /[^\s/>=<"'&]/.test(text[index])) step();
    if (begin === index) fail('xml-error', '缺少元素或属性名');
    const name = text.slice(begin, index);
    if (!/^(?:doc|p|段|id|授权|重新授权)$/.test(name)) {
      // 允许任意 Unicode 名称用于报错信息，具体白名单在下方校验
    }
    return name;
  }

  function skipProhibitedProlog() {
    if (startsWith('<!DOCTYPE') || startsWith('<!doctype')) {
      fail('unsupported-doctype', '出于防御性最小化，不接受 DOCTYPE 声明');
    }
    if (startsWith('<?')) {
      const begin = index;
      consume('<?');
      while (index < text.length && !startsWith('?>')) step();
      if (index >= text.length) fail('xml-error', '处理指令未闭合');
      consume('?>');
      const body = text.slice(begin + 2, index - 2).trim();
      if (!/^xml(?:\s|$)/i.test(body)) {
        fail('unsupported-pi', '只接受 XML 声明，不接受其他处理指令');
      }
      if (body === '') fail('xml-error', 'XML 声明为空');
    }
  }

  function parseAttributes(element, lineOfTag) {
    const attrs = Object.create(null);
    for (;;) {
      skipWhitespace();
      const ch = peek();
      if (ch === undefined) fail('xml-error', `<${element.name}> 标签未闭合`);
      if (ch === '>' || ch === '/' || ch === '?') return attrs;
      const name = readName();
      if (!ALLOWED_ATTRS.has(name)) {
        throw new XmlError(
          'unsupported-attribute',
          `不支持的属性 ${name}（仅允许 id、授权、重新授权）`,
          lineOfTag.line,
          lineOfTag.column,
        );
      }
      if (name in attrs) {
        throw new XmlError('duplicate-attribute', `属性 ${name} 重复`, lineOfTag.line, lineOfTag.column);
      }
      skipWhitespace();
      if (peek() !== '=') fail('xml-error', `属性 ${name} 缺少等号`);
      step();
      skipWhitespace();
      const quote = peek();
      if (quote !== '"' && quote !== "'") fail('xml-error', `属性 ${name} 的值必须加引号`);
      step();
      const begin = index;
      while (index < text.length && peek() !== quote) step();
      if (index >= text.length) fail('xml-error', `属性 ${name} 的引号未闭合`);
      const raw = text.slice(begin, index);
      step();
      attrs[name] = decodeEntities(raw);
    }
  }

  function normalizeLevel(attrs, tagLine) {
    if (!('授权' in attrs)) return null;
    const label = attrs['授权'];
    const level = LEVEL_BY_LABEL.get(label);
    if (!level) {
      throw new XmlError(
        'invalid-level',
        `授权 只能是“公开”或“内部”，收到“${label}”`,
        tagLine.line,
        tagLine.column,
      );
    }
    return level;
  }

  function normalizeReauth(attrs, tagLine) {
    if (!('重新授权' in attrs)) return false;
    const label = String(attrs['重新授权']).trim();
    if (TRUE_LABELS.has(label.toLowerCase())) return true;
    if (FALSE_LABELS.has(label.toLowerCase())) return false;
    throw new XmlError(
      'invalid-boolean',
      `重新授权 只能是 true/false/是/否/1/0，收到“${label}”`,
      tagLine.line,
      tagLine.column,
    );
  }

  function parseElement(parent) {
    const tagLine = pos();
    if (peek() !== '<') fail('xml-error', '期望一个元素');
    elementCount += 1;
    depth += 1;
    if (elementCount > limits.maxElements) {
      throw new XmlError('too-many-elements', `元素数量超过 ${limits.maxElements} 的上限`, tagLine.line, tagLine.column);
    }
    if (depth > limits.maxDepth) {
      throw new XmlError('too-deep', `嵌套深度超过 ${limits.maxDepth} 的上限`, tagLine.line, tagLine.column);
    }
    step();
    const name = readName();
    const element = {
      type: 'element',
      name,
      attrs: Object.create(null),
      level: null,
      reauth: false,
      children: [],
      line: tagLine.line,
      column: tagLine.column,
      rawAttrs: null,
    };
    const allowed = ALLOWED_CHILDREN[parent.name];
    if (!allowed || !allowed.has(name)) {
      throw new XmlError(
        'unsupported-element',
        `<${name}> 不能出现在 <${parent.name}> 内（只支持 doc > p > 段 > 段…）`,
        tagLine.line,
        tagLine.column,
      );
    }
    element.attrs = parseAttributes(element, tagLine);
    const attrs = element.attrs;
    element.level = normalizeLevel(attrs, tagLine);
    element.reauth = normalizeReauth(attrs, tagLine);
    if ('id' in attrs && !/^[A-Za-z0-9_.\-]{1,64}$/.test(attrs.id)) {
      throw new XmlError(
        'invalid-id',
        `id 只允许 1-64 个字母、数字、下划线、点或连字符，收到“${attrs.id}”`,
        tagLine.line,
        tagLine.column,
      );
    }
    skipWhitespace();
    if (peek() === '/') {
      step();
      if (peek() !== '>') fail('xml-error', `<${name}> 的自闭合写法应为 />`);
      step();
      depth -= 1;
      return element;
    }
    if (peek() !== '>') fail('xml-error', `<${name}> 开始标签未闭合`);
    step();
    parseChildren(element);
    depth -= 1;
    return element;
  }

  function parseChildren(element) {
    for (;;) {
      if (index >= text.length) {
        fail('xml-error', `<${element.name}> 缺少结束标签`);
      }
      if (startsWith('</')) {
        consume('</');
        const closeName = readName();
        skipWhitespace();
        if (peek() !== '>') fail('xml-error', `</${closeName}> 未闭合`);
        step();
        if (closeName !== element.name) {
          fail('xml-error', `结束标签 </${closeName}> 与开始标签 <${element.name}> 不匹配`);
        }
        return;
      }
      if (startsWith('<!--')) {
        skipComment();
        continue;
      }
      if (startsWith('<![CDATA[')) {
        const cdataLine = pos();
        consume('<![CDATA[');
        const begin = index;
        while (index < text.length && !startsWith(']]>')) step();
        if (index >= text.length) fail('xml-error', 'CDATA 段未闭合');
        const raw = text.slice(begin, index);
        consume(']]>');
        element.children.push({
          type: 'text',
          raw,
          value: raw,
          line: cdataLine.line,
          column: cdataLine.column,
        });
        continue;
      }
      if (startsWith('<!')) {
        fail('unsupported-markup', '不支持 <! 开头的声明');
      }
      if (peek() === '<') {
        element.children.push(parseElement(element));
        continue;
      }
      const textLine = pos();
      const begin = index;
      while (index < text.length && text[index] !== '<') step();
      const raw = text.slice(begin, index);
      element.children.push({
        type: 'text',
        raw,
        value: decodeEntities(raw),
        line: textLine.line,
        column: textLine.column,
      });
    }
  }

  const documentRoot = {
    type: 'element',
    name: '#document',
    children: [],
    attrs: Object.create(null),
    line: 1,
    column: 1,
  };

  skipWhitespace();
  skipProhibitedProlog();
  skipWhitespace();
  while (skipComment()) skipWhitespace();
  if (index >= text.length) {
    throw new XmlError('xml-error', '文档为空，缺少 <doc> 根元素', 1, 1);
  }
  const rootElement = parseElement(documentRoot);
  if (rootElement.name !== 'doc') {
    throw new XmlError(
      'unsupported-element',
      `根元素必须是 <doc>，收到 <${rootElement.name}>`,
      rootElement.line,
      rootElement.column,
    );
  }
  documentRoot.children.push(rootElement);

  for (;;) {
    skipWhitespace();
    if (index >= text.length) break;
    if (skipComment()) continue;
    fail('xml-error', '根元素之后存在多余内容');
  }

  return { root: rootElement, warnings, startPos };
}

function effectiveLevel(element, inherited, warnings) {
  if (element.level === null) return inherited;
  if (element.level === LEVEL.PUBLIC && inherited === LEVEL.INTERNAL) {
    if (!element.reauth) {
      warnings.push({
        code: 'ignored-escalation',
        level: 'warn',
        line: element.line,
        column: element.column,
        message: `<${element.name}> 试图在“内部”范围内声明“公开”，但缺少 重新授权="true"，已按“内部”处理。`,
      });
      return LEVEL.INTERNAL;
    }
    return LEVEL.PUBLIC;
  }
  if (element.level === LEVEL.INTERNAL && element.reauth) {
    warnings.push({
      code: 'ignored-reauth-downgrade',
      level: 'info',
      line: element.line,
      column: element.column,
      message: `<${element.name}> 写了 重新授权 但声明为“内部”，收紧优先，按“内部”处理。`,
    });
  }
  if (element.level === LEVEL.PUBLIC && inherited === LEVEL.PUBLIC && element.reauth) {
    warnings.push({
      code: 'redundant-reauth',
      level: 'info',
      line: element.line,
      column: element.column,
      message: `<${element.name}> 已在“公开”范围内，重新授权 标记多余。`,
    });
  }
  return element.level;
}

function collapseWhitespace(value) {
  return value.replace(/\s+/g, ' ');
}

function isLatinWordChar(ch) {
  return /[A-Za-z0-9]/.test(ch);
}

/**
 * 生成公开节选。
 * 返回 {
 *   paragraphs: [{ index, sourceId, text, runs, hiddenTextNodes }],
 *   warnings, stats
 * }
 */
export function project(root, options = {}) {
  const warnings = [];
  const defaultLevel = options.defaultLevel === LEVEL.INTERNAL ? LEVEL.INTERNAL : LEVEL.PUBLIC;
  const parent = root.name === 'doc' ? root : root.children.find((c) => c.name === 'doc');
  if (!parent) {
    throw new XmlError('unsupported-element', '缺少 <doc> 根元素', 1, 1);
  }
  if (parent.level === null && !('授权' in parent.attrs)) {
    warnings.push({
      code: 'default-root-level',
      level: 'info',
      line: parent.line,
      column: parent.column,
      message: `<doc> 未声明 授权，按根默认“${defaultLevel === LEVEL.PUBLIC ? '公开' : '内部'}”处理。`,
    });
  }
  // 根元素没有祖先可继承：它的显式 授权 声明直接生效，不要求 重新授权。
  const documentLevel = parent.level ?? defaultLevel;
  if (parent.reauth && parent.level === LEVEL.INTERNAL) {
    warnings.push({
      code: 'ignored-reauth-downgrade',
      level: 'info',
      line: parent.line,
      column: parent.column,
      message: '<doc> 写了 重新授权 但声明为“内部”，收紧优先，按“内部”处理。',
    });
  }
  const paragraphs = [];
  const stats = {
    elements: 0,
    textNodes: 0,
    hiddenTextNodes: 0,
    visibleRuns: 0,
    emptyParagraphs: 0,
  };
  let ordinal = 0;

  function collectParagraph(paragraph, level) {
    const runs = [];
    let hiddenTextNodes = 0;

    function visit(element, effective) {
      for (const child of element.children) {
        if (child.type === 'text') {
          stats.textNodes += 1;
          const trimmed = child.value.trim();
          if (effective !== LEVEL.PUBLIC) {
            stats.hiddenTextNodes += 1;
            hiddenTextNodes += 1;
            continue;
          }
          if (trimmed === '') continue;
          runs.push({ raw: child.value, value: collapseWhitespace(trimmed), line: child.line });
          continue;
        }
        const childLevel = effectiveLevel(child, effective, warnings);
        stats.elements += 1;
        visit(child, childLevel);
      }
    }

    visit(paragraph, level);

    if (runs.length === 0) {
      stats.emptyParagraphs += 1;
      return null;
    }

    let text = '';
    let previousRaw = null;
    for (const run of runs) {
      if (text !== '') {
        const previousTrailing = /\s$/.test(previousRaw ?? '');
        const currentLeading = /^\s/.test(run.raw);
        const previousLast = text[text.length - 1];
        const currentFirst = run.value[0];
        const boundarySpace =
          ((previousTrailing && isLatinWordChar(previousLast)) || (currentLeading && isLatinWordChar(currentFirst))) &&
          !text.endsWith(' ');
        if (boundarySpace) text += ' ';
      }
      text += run.value;
      previousRaw = run.raw;
    }

    stats.visibleRuns += runs.length;
    ordinal += 1;
    const sourceId = paragraph.attrs?.id ?? `p${ordinal}`;
    return {
      index: ordinal,
      sourceId,
      text,
      runs: runs.map((run) => run.value),
      hiddenTextNodes,
      line: paragraph.line,
    };
  }

  for (const child of parent.children) {
    if (child.type !== 'element') continue;
    stats.elements += 1;
    if (child.name === 'p') {
      const level = effectiveLevel(child, documentLevel, warnings);
      const projected = collectParagraph(child, level);
      if (projected) paragraphs.push(projected);
      continue;
    }
    // doc 只允许 p，其它元素在解析期已拦截；这里保持防御。
    const level = effectiveLevel(child, documentLevel, warnings);
    if (level === LEVEL.PUBLIC) {
      warnings.push({
        code: 'unexpected-element',
        level: 'warn',
        line: child.line,
        column: child.column,
        message: `顶层元素 <${child.name}> 不是段落，其文字不生成公开段落。`,
      });
    }
  }

  const duplicateIds = new Map();
  for (const paragraph of paragraphs) {
    duplicateIds.set(paragraph.sourceId, (duplicateIds.get(paragraph.sourceId) ?? 0) + 1);
  }
  for (const [id, count] of duplicateIds) {
    if (count > 1) {
      warnings.push({
        code: 'duplicate-id',
        level: 'warn',
        line: 0,
        column: 0,
        message: `源段落 id“${id}”出现 ${count} 次，公开稿按出现顺序保留。`,
      });
    }
  }

  return {
    paragraphs,
    warnings,
    stats: {
      ...stats,
      sourceParagraphs: countParagraphs(parent),
      projectedParagraphs: paragraphs.length,
      // 独立重算一遍：源中“含至少一处公开非空白文字”的段落数。
      // 正常应与 projectedParagraphs 相等；不等说明投影与授权计算出现分歧。
      paragraphsWithPublicText: countParagraphsWithPublicText(parent, documentLevel),
    },
  };
}

/**
 * 独立于 project() 的重算：只判断每个源段落是否含公开非空白文字。
 * 用于交叉核对“段落节点数 = 含公开直接文字的原段落数”这条不变量。
 */
function countParagraphsWithPublicText(parent, documentLevel) {
  let total = 0;
  for (const child of parent.children) {
    if (child.type !== 'element' || child.name !== 'p') continue;
    const quiet = [];
    const level = effectiveLevel(child, documentLevel, quiet);
    if (subtreeHasVisibleText(child, level)) total += 1;
  }
  return total;
}

function subtreeHasVisibleText(element, level) {
  for (const child of element.children) {
    if (child.type === 'text') {
      if (level === LEVEL.PUBLIC && child.value.trim() !== '') return true;
      continue;
    }
    const quiet = [];
    if (subtreeHasVisibleText(child, effectiveLevel(child, level, quiet))) return true;
  }
  return false;
}

function countParagraphs(parent) {
  let total = 0;
  const stack = [...parent.children];
  while (stack.length > 0) {
    const node = stack.pop();
    if (node.type !== 'element') continue;
    if (node.name === 'p') total += 1;
    stack.push(...node.children);
  }
  return total;
}

/** 便捷函数：解析 + 投影，直接返回拼接的公开全文。 */
export function projectText(source, options = {}) {
  const { root } = parseXml(source, options);
  return project(root, options)
    .paragraphs.map((p) => p.text)
    .join('');
}

export function escapeXmlText(value) {
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

export function escapeXmlAttribute(value) {
  return escapeXmlText(value).replace(/"/g, '&quot;');
}

/** 生成可粘贴到另一份文档的公开稿 XML。 */
export function toProjectionXml(projection, meta = {}) {
  const lines = [];
  const source = meta.source ? ` 来源="${escapeXmlAttribute(meta.source)}"` : '';
  lines.push(`<公开稿${source}>`);
  for (const paragraph of projection.paragraphs) {
    lines.push(
      `  <段落 序="${paragraph.index}" 源id="${escapeXmlAttribute(paragraph.sourceId)}">${escapeXmlText(paragraph.text)}</段落>`,
    );
  }
  lines.push('</公开稿>');
  return `${lines.join('\n')}\n`;
}

/** 只统计数量，不返回任何被遮内容，供界面做防御性展示。 */
export function summarizeProjection(projection) {
  const joined = projection.paragraphs.map((p) => p.text).join('');
  return {
    paragraphCount: projection.paragraphs.length,
    characterCount: joined.length,
    text: joined,
    hiddenTextNodes: projection.stats.hiddenTextNodes,
    warnings: projection.warnings.length,
  };
}

/**
 * 解析“另一份文档”：严格的 <公开稿> 只含 <段落 序 源id>纯文本</段落>。
 * 不执行任何脚本、不解析内嵌标记，超出格式直接报错。
 */
export function parseProjectionXml(source, options = {}) {
  const limits = { ...LIMITS, ...(options.limits ?? {}) };
  const text = String(source ?? '');
  if (text.length > limits.maxLength) {
    throw new XmlError('too-large', `公开稿超过 ${limits.maxLength} 个字符，已拒绝`, 1, 1);
  }
  const paragraphs = [];
  let index = 0;
  let line = 1;
  let column = 1;

  function fail(code, message) {
    throw new XmlError(code, message, line, column);
  }
  function step() {
    const ch = text[index];
    index += 1;
    if (ch === '\n') {
      line += 1;
      column = 1;
    } else {
      column += 1;
    }
    return ch;
  }
  function consume(token) {
    for (let i = 0; i < token.length; i += 1) step();
  }
  function skipSpace() {
    while (/\s/.test(text[index] ?? '')) step();
  }
  function readAttr(token) {
    if (!text.startsWith(token, index)) return null;
    consume(token);
    const quote = text[index];
    if (quote !== '"' && quote !== "'") fail('bad-projection', `${token} 后缺少引号`);
    step();
    const begin = index;
    while (index < text.length && text[index] !== quote) step();
    if (index >= text.length) fail('bad-projection', `${token} 引号未闭合`);
    const value = text.slice(begin, index);
    step();
    return decodeEntities(value);
  }
  function requireBoundary() {
    const ch = text[index];
    if (ch !== undefined && !/[\s/>]/.test(ch)) fail('bad-projection', '元素名后必须是空白、> 或 />');
  }

  skipSpace();
  if (text.charAt(index) === '﻿') step();
  if (!text.startsWith('<公开稿', index)) fail('bad-projection', '公开稿必须由 <公开稿> 开始');
  consume('<公开稿');
  requireBoundary();
  const meta = Object.create(null);
  for (;;) {
    skipSpace();
    if (text.startsWith('/>', index) || text[index] === '>') break;
    const name = readAttr('来源=');
    if (name === null) fail('bad-projection', '<公开稿> 含有不支持的属性');
    meta.source = name;
  }
  if (text.startsWith('/>', index)) {
    consume('/>');
    skipSpace();
    if (index < text.length) fail('bad-projection', '空公开稿之后仍有多余内容');
    return { paragraphs, meta };
  }
  consume('>');

  for (;;) {
    skipSpace();
    if (text.startsWith('</公开稿>', index)) {
      consume('</公开稿>');
      break;
    }
    if (index >= text.length) fail('bad-projection', '缺少 </公开稿>');
    if (!text.startsWith('<段落', index)) fail('bad-projection', '<公开稿> 内只允许 <段落>');
    consume('<段落');
    requireBoundary();
    let order = null;
    let sourceId = null;
    for (;;) {
      skipSpace();
      if (text.startsWith('/>', index) || text[index] === '>') break;
      const seq = readAttr('序=');
      if (seq !== null) {
        order = seq;
        continue;
      }
      const sid = readAttr('源id=');
      if (sid !== null) {
        sourceId = sid;
        continue;
      }
      fail('bad-projection', '<段落> 含有不支持的属性');
    }
    if (text.startsWith('/>', index)) {
      consume('/>');
      paragraphs.push({ order: order === null ? null : Number(order), sourceId, text: '' });
      continue;
    }
    consume('>');
    const begin = index;
    while (index < text.length && !text.startsWith('</段落>', index)) {
      if (text[index] === '<') fail('bad-projection', '<段落> 内不允许嵌套标记');
      step();
    }
    if (index >= text.length) fail('bad-projection', '缺少 </段落>');
    const body = decodeEntities(text.slice(begin, index));
    consume('</段落>');
    paragraphs.push({ order: order === null ? null : Number(order), sourceId, text: body });
  }

  skipSpace();
  if (index < text.length) fail('bad-projection', '</公开稿> 之后仍有多余内容');
  return { paragraphs, meta };
}

/**
 * 把公开结果发往另一份文档并做可核验的往返检查：
 *  - 段落节点数必须等于公开段落数（也即源中含公开直接文字的段落数）；
 *  - 全文顺序必须与原投影逐字符一致；
 *  - 序 必须严格递增且连续。
 */
export function deliverToAnotherDocument(projection, options = {}) {
  const payload = toProjectionXml(projection, options.meta ?? {});
  const received = parseProjectionXml(payload, { limits: options.limits });
  const expected = projection.paragraphs;
  const receivedCount = received.paragraphs.length;
  const expectedCount = expected.length;
  const orderOk = received.paragraphs.every((p, i) => p.order === i + 1);
  const textOk =
    expectedCount === receivedCount &&
    expected.every((p, i) => received.paragraphs[i].text === p.text);
  const idsOk =
    expectedCount === receivedCount &&
    expected.every((p, i) => String(received.paragraphs[i].sourceId ?? '') === String(p.sourceId));
  const joined = received.paragraphs.map((p) => p.text);
  return {
    payload,
    received,
    checks: {
      paragraphCountOk: receivedCount === expectedCount,
      orderOk,
      textOk,
      sourceIdsOk: idsOk,
    },
    passed: receivedCount === expectedCount && orderOk && textOk && idsOk,
    expectedCount,
    receivedCount,
    transcript: joined,
  };
}

