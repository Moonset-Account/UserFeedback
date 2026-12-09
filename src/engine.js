/**
 * engine.js — 排版纸样“脱敏节选”引擎（环境无关，无 DOM 依赖）
 *
 * 职责：
 *  1. 解析源稿 HTML 与样式表（含 var()、background 简写、@media、注释）；
 *  2. 仅保留获准公开的三种底色，重写为固定的 3 条底色规则；
 *  3. 丢弃一切背景图（内部纹理地址、数据 URI 等），并清洗内部地址属性与注释；
 *  4. 保持原文文字与段落顺序不变；
 *  5. 输出序列化 HTML 与可核验的转换报告。
 *
 * 纯函数设计：Node 构建脚本、浏览器入口、自动化测试共用同一份实现。
 */

export const DEFAULT_CONFIG = {
  // 获准公开的三种纸样底色（顺序即 surface 编号）
  approvedColors: ['#f4ead5', '#ead9bd', '#dfe7e2'],
  // 内部审样地址特征（合成样例，仅 localhost 下出现）
  // 负向后顾确保是路径片段而非某域名的后缀（如 not-internal/...）
  internalPatterns: [
    /(?<![\w.])\/internal\//,
    /(^|\/\/)internal\.example\b/,
    /(^|\/\/)intra\.sample\b/,
  ],
  blockTags: [
    'p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'header', 'footer',
    'section', 'article', 'div', 'figure', 'figcaption',
    'blockquote', 'ul', 'ol', 'table', 'main',
  ],
  voidTags: ['area', 'base', 'br', 'col', 'embed', 'hr', 'img',
    'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'],
  maxVarDepth: 12,
};

/* ---------------- CSS 解析 ---------------- */

function stripComments(css) {
  return css.replace(/\/\*[\s\S]*?\*\//g, '');
}

/** 引号与括号感知的声明切分（data URI 等可在 url(...) 内合法包含 ';' 与 ':'） */
function splitDeclarations(body) {
  const decls = [];
  let buf = '';
  let quote = null;
  let depth = 0;
  for (let i = 0; i < body.length; i++) {
    const ch = body[i];
    if (quote) {
      buf += ch;
      if (ch === quote && body[i - 1] !== '\\') quote = null;
    } else if (ch === '"' || ch === "'") {
      quote = ch;
      buf += ch;
    } else if (ch === '(') {
      depth++;
      buf += ch;
    } else if (ch === ')') {
      depth = Math.max(0, depth - 1);
      buf += ch;
    } else if (ch === ';' && depth === 0) {
      if (buf.trim()) decls.push(buf.trim());
      buf = '';
    } else {
      buf += ch;
    }
  }
  if (buf.trim()) decls.push(buf.trim());
  return decls;
}

/**
 * 解析样式表为规则列表。
 * @returns {{selector:string, declarations:Map<string,string>, media:?string, raw:string}[]}
 */
export function parseStyleSheet(cssText) {
  const css = stripComments(cssText || '');
  const rules = [];

  function parse(from, mediaContext) {
    let i = from;
    while (i < css.length) {
      const open = css.indexOf('{', i);
      if (open === -1) return css.length;
      const head = css.slice(i, open).trim();
      // 找到匹配的右花括号
      let depth = 1;
      let j = open + 1;
      let quote = null;
      while (j < css.length && depth > 0) {
        const ch = css[j];
        if (quote) {
          if (ch === quote && css[j - 1] !== '\\') quote = null;
        } else if (ch === '"' || ch === "'") {
          quote = ch;
        } else if (ch === '{') {
          depth++;
        } else if (ch === '}') {
          depth--;
        }
        j++;
      }
      const body = css.slice(open + 1, j - 1);

      if (head.startsWith('@media')) {
        const mediaName = head.replace(/^@media\s*/, '');
        i = parse(open + 1, mediaName);
        continue;
      }
      if (!head.startsWith('@')) {
        const declarations = new Map();
        for (const decl of splitDeclarations(body)) {
          const colon = decl.indexOf(':');
          if (colon > 0) {
            // 只按第一个冒号切分：值中可能含 ':'（如 data URI）
            const prop = decl.slice(0, colon).trim().toLowerCase();
            const value = decl.slice(colon + 1).trim();
            if (prop) declarations.set(prop, value);
          }
        }
        for (const selector of head.split(',').map((s) => s.trim()).filter(Boolean)) {
          rules.push({ selector, declarations, media: mediaContext, raw: head });
        }
      }
      i = j;
    }
    return i;
  }

  parse(0, null);
  return rules;
}

/* ---------------- 变量与颜色 ---------------- */

const VAR_RE = /var\(\s*(--[A-Za-z0-9_-]+)\s*(?:,\s*([^)]*))?\)/;

/** 递归解析 var()，支持 fallback 与嵌套变量 */
export function resolveVariables(value, variables) {
  if (value == null) return '';
  let out = String(value);
  let guard = 0;
  while (VAR_RE.test(out) && guard++ < DEFAULT_CONFIG.maxVarDepth) {
    out = out.replace(VAR_RE, (full, name, fallback) => {
      if (variables.has(name)) return variables.get(name);
      return fallback !== undefined ? fallback : '';
    });
  }
  return out;
}

/**
 * 提取值中的 url(...) 地址（去引号）。
 * 采用括号深度扫描而非纯正则，以正确处理值中含 ')' 的 data URI。
 */
export function extractUrls(value) {
  if (!value) return [];
  const urls = [];
  const text = String(value);
  let i = 0;
  while (i < text.length) {
    const at = text.indexOf('url(', i);
    if (at === -1) break;
    let depth = 1;
    let j = at + 4;
    let quote = null;
    while (j < text.length && depth > 0) {
      const ch = text[j];
      if (quote) {
        if (ch === quote && text[j - 1] !== '\\') quote = null;
      } else if (ch === '"' || ch === "'") {
        quote = ch;
      } else if (ch === '(') {
        depth++;
      } else if (ch === ')') {
        depth--;
        if (depth === 0) break;
      }
      j++;
    }
    const inner = text.slice(at + 4, j).trim();
    const unquoted = inner.startsWith('"') || inner.startsWith("'")
      ? inner.slice(1, -1)
      : inner;
    urls.push(unquoted.trim());
    i = j + 1;
  }
  return urls;
}

const HEX_RE = /#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})\b/;
const RGB_RE = /rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*[\d.]+\s*)?\)/;

/** 颜色归一化为 6 位小写 hex；无法识别则返回 null */
export function normalizeColor(value) {
  if (!value) return null;
  const hex = value.match(HEX_RE);
  if (hex) {
    let h = hex[0].slice(1).toLowerCase();
    if (h.length === 3) h = h.split('').map((c) => c + c).join('');
    return `#${h}`;
  }
  const rgb = value.match(RGB_RE);
  if (rgb) {
    return '#' + rgb.slice(1, 4)
      .map((n) => Number(n).toString(16).padStart(2, '0')).join('');
  }
  return null;
}

/** 从 background 简写或 background-color 中取颜色 */
function colorFromDeclaration(prop, value, variables) {
  const resolved = resolveVariables(value, variables);
  if (prop === 'background-color') return normalizeColor(resolved);
  if (prop === 'background') {
    const hex = resolved.match(HEX_RE);
    if (hex) return normalizeColor(hex[0]);
    const rgb = resolved.match(RGB_RE);
    if (rgb) return normalizeColor(rgb[0]);
  }
  return null;
}

function declarationHasImage(prop, value, variables) {
  const resolved = resolveVariables(value, variables);
  if (prop === 'background-image') {
    return /url\(/.test(resolved) && !/^\s*none\s*$/.test(resolved);
  }
  if (prop === 'background') {
    return /url\(/.test(resolved);
  }
  return false;
}

/* ---------------- 极简 HTML 解析（仅服务本项目受控源稿） ---------------- */

const VOID_TAGS = new Set(DEFAULT_CONFIG.voidTags);

export function parseHtml(html) {
  let pos = 0;

  function parseNodes(parent, untilTag) {
    let textBuf = '';
    const flushText = () => {
      if (textBuf) {
        parent.children.push({ type: 'text', raw: textBuf, parent });
        textBuf = '';
      }
    };

    while (pos < html.length) {
      const lt = html.indexOf('<', pos);
      if (lt === -1) {
        textBuf += html.slice(pos);
        pos = html.length;
        break;
      }
      textBuf += html.slice(pos, lt);

      if (html.startsWith('<!--', lt)) {
        const end = html.indexOf('-->', lt + 4);
        const stop = end === -1 ? html.length : end + 3;
        flushText();
        parent.children.push({ type: 'comment', raw: html.slice(lt, stop), parent });
        pos = stop;
        continue;
      }
      if (html[lt + 1] === '!') {
        const end = html.indexOf('>', lt);
        const stop = end === -1 ? html.length : end + 1;
        flushText();
        parent.children.push({ type: 'doctype', raw: html.slice(lt, stop), parent });
        pos = stop;
        continue;
      }
      if (html[lt + 1] === '/') {
        const end = html.indexOf('>', lt);
        const tagName = html.slice(lt + 2, end === -1 ? html.length : end)
          .trim().toLowerCase();
        flushText();
        pos = end === -1 ? html.length : end + 1;
        if (untilTag && tagName === untilTag) return;
        continue; // 孤立闭合标签：跳过
      }

      const end = html.indexOf('>', lt);
      if (end === -1) {
        textBuf += html.slice(lt);
        pos = html.length;
        break;
      }
      const tagSource = html.slice(lt + 1, end);
      const selfClose = tagSource.endsWith('/');
      const inner = selfClose ? tagSource.slice(0, -1) : tagSource;
      const nameMatch = inner.match(/^[A-Za-z][A-Za-z0-9-]*/);
      if (!nameMatch) {
        textBuf += html.slice(lt, end + 1);
        pos = end + 1;
        continue;
      }
      const tag = nameMatch[0].toLowerCase();
      const attrs = {};
      const attrRe = /([A-Za-z_:][\w:.-]*)(?:\s*=\s*("([^"]*)"|'([^']*)'|([^\s>]+)))?/g;
      let am;
      const attrPart = inner.slice(nameMatch[0].length);
      while ((am = attrRe.exec(attrPart)) !== null) {
        attrs[am[1].toLowerCase()] = am[3] ?? am[4] ?? am[5] ?? '';
      }
      flushText();
      const node = { type: 'element', tag, attrs, children: [], parent };

      if (selfClose || VOID_TAGS.has(tag)) {
        if (VOID_TAGS.has(tag)) node.void = true;
        parent.children.push(node);
        pos = end + 1;
      } else {
        parent.children.push(node);
        pos = end + 1;
        parseNodes(node, tag);
      }
    }
    flushText();
  }

  const root = { type: 'root', tag: '#root', attrs: {}, children: [], parent: null };
  parseNodes(root, null);
  return root;
}

export function walk(node, fn) {
  fn(node);
  for (const child of node.children ?? []) walk(child, fn);
}

export function findElements(node, predicate) {
  const out = [];
  walk(node, (n) => {
    if (n.type === 'element' && predicate(n)) out.push(n);
  });
  return out;
}

/* ---------------- 选择器匹配（覆盖受控源稿所需语法） ---------------- */

function selectorMatches(selector, el) {
  // 仅取最后一级组合子（支持 "body p" 这类后代选择器的末段匹配）
  const compound = selector.split(/\s*>\s*|\s+/).pop();
  // 在 . 或 # 前切分，例如 "a.link#x" → ["a", ".link", "#x"]
  const parts = compound.split(/(?=[.#])/).filter(Boolean);
  for (const part of parts) {
    if (part.startsWith('.')) {
      const cls = (el.attrs.class || '').split(/\s+/).filter(Boolean);
      if (!cls.includes(part.slice(1))) return false;
    } else if (part.startsWith('#')) {
      if (el.attrs.id !== part.slice(1)) return false;
    } else if (part === '*' || part === ':root') {
      if (part === ':root' && el.tag !== 'html') return false;
    } else if (/^[a-z][a-z0-9]*$/.test(part)) {
      if (el.tag !== part) return false;
    } else {
      return false; // 未支持的选择器（伪类/属性选择器等）保守不匹配
    }
  }
  return true;
}

/* ---------------- 内部地址判定 ---------------- */

export function isInternalUrl(url, config = DEFAULT_CONFIG) {
  const u = String(url || '').trim();
  if (!u) return false;
  return config.internalPatterns.some((re) => re.test(u));
}

/* ---------------- 序列化 ---------------- */

function escapeAttr(v) {
  return String(v).replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');
}

function escapeText(v) {
  return String(v)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

export function serialize(node) {
  if (node.type === 'text') return escapeText(node.raw);
  if (node.type === 'comment' || node.type === 'doctype') return '';
  if (node.type === 'root') return node.children.map(serialize).join('');
  const attrText = Object.entries(node.attrs)
    .map(([k, v]) => ` ${k}="${escapeAttr(v)}"`)
    .join('');
  if (node.void || VOID_TAGS.has(node.tag)) {
    return `<${node.tag}${attrText}>`;
  }
  return `<${node.tag}${attrText}>${node.children.map(serialize).join('')}</${node.tag}>`;
}

/* ---------------- 主转换流程 ---------------- */

export function transform(sourceHtml, config = DEFAULT_CONFIG) {
  const removedUrls = [];
  const violations = [];
  const tree = parseHtml(sourceHtml);

  // 1. 汇总样式表与 :root 变量
  const styleEls = findElements(tree, (el) => el.tag === 'style');
  const cssText = styleEls.map((el) =>
    el.children.filter((c) => c.type === 'text').map((c) => c.raw).join('\n')).join('\n');
  const rules = parseStyleSheet(cssText);
  const variables = new Map();
  for (const rule of rules) {
    if (rule.selector === ':root' || rule.selector === 'html') {
      for (const [k, v] of rule.declarations) {
        variables.set(k, v);
        // 变量定义自身若含内部地址，先记录一次（where 标记为变量定义）
        for (const u of extractUrls(v)) {
          if (u) removedUrls.push({ url: u, where: 'css-variable', element: rule.selector });
        }
      }
    }
  }

  // 2. 删除源稿 <style> 与注释
  const removeNode = (target) => {
    const siblings = target.parent.children;
    const idx = siblings.indexOf(target);
    if (idx >= 0) siblings.splice(idx, 1);
  };
  styleEls.forEach(removeNode);
  findElements(tree, (el) => el.type === 'comment').forEach(removeNode);

  // 3. 颜色 → surface 类映射
  const colorToSurface = new Map(
    config.approvedColors.map((c, idx) => [c.toLowerCase(), `surface-${idx + 1}`]),
  );
  const usedSurfaces = new Set();
  const blockTags = new Set(config.blockTags);
  const blockSeq = [];

  const computeBackground = (el) => {
    let color = null;
    let hasImage = false;

    const applyDecls = (decls) => {
      for (const [prop, rawValue] of decls) {
        if (!prop.startsWith('background')) continue;
        const resolved = resolveVariables(rawValue, variables);
        for (const u of extractUrls(resolved)) {
          if (u) removedUrls.push({ url: u, where: 'css', element: el.tag });
        }
        if (declarationHasImage(prop, rawValue, variables)) hasImage = true;
        const c = colorFromDeclaration(prop, rawValue, variables);
        if (c) color = c;
      }
    };

    for (const rule of rules) {
      // :root / html 仅用于收集自定义变量，不作为普通元素的样式规则参与匹配
      if (rule.selector === ':root' || rule.selector === 'html') continue;
      if (selectorMatches(rule.selector, el)) applyDecls(rule.declarations);
    }
    if (el.attrs.style) {
      const inline = new Map();
      for (const decl of splitDeclarations(el.attrs.style)) {
        const colon = decl.indexOf(':');
        if (colon > 0) {
          // 只按第一个冒号切分，避免 data URI 等含 ':' 的值被截断
          inline.set(decl.slice(0, colon).trim().toLowerCase(), decl.slice(colon + 1).trim());
        }
      }
      applyDecls(inline);
    }
    return { color, hasImage };
  };

  // 4. 逐块改写
  const blocks = findElements(tree, (el) => blockTags.has(el.tag));
  blocks.forEach((el, idx) => {
    const { color, hasImage } = computeBackground(el);
    const entry = { index: idx + 1, tag: el.tag, color, hasImage, surface: null };

    delete el.attrs.style;
    delete el.attrs.class;

    if (color) {
      const surface = colorToSurface.get(color.toLowerCase());
      if (surface) {
        el.attrs.class = surface;
        usedSurfaces.add(surface);
        entry.surface = surface;
      } else {
        // 非公开底色：保守以内联颜色保留，不占用公开底色规则
        el.attrs.style = `background-color: ${color};`;
        entry.unapproved = true;
      }
    }
    blockSeq.push(entry);
  });

  // 5. 清洗内部地址属性（src/href 等）与任何残留内部引用
  walk(tree, (el) => {
    if (el.type !== 'element') return;
    for (const [name, value] of Object.entries(el.attrs)) {
      const urls = name === 'srcset'
        ? value.split(',').map((part) => part.trim().split(/\s+/)[0])
        : [value];
      for (const u of urls) {
        if (isInternalUrl(u, config)) {
          removedUrls.push({ url: u, where: `attr:${name}`, element: el.tag });
          delete el.attrs[name];
          break;
        }
      }
    }
  });

  // 6. 提取标题
  const titleEl = findElements(tree, (el) => el.tag === 'title')[0];
  const sourceTitle = titleEl
    ? titleEl.children.filter((c) => c.type === 'text').map((c) => c.raw).join('').trim()
    : '公开节选';

  // 7. 生成固定 3 条公开底色规则的新样式表
  const surfaceRules = config.approvedColors
    .map((c, idx) => `.surface-${idx + 1} { background-color: ${c}; }`)
    .join('\n  ');
  const generatedCss = `  body {
    margin: 0;
    padding: 32px;
    color: #2a2620;
    background-color: ${config.approvedColors[0]};
    font-family: "Songti SC", "Noto Serif CJK SC", serif;
    line-height: 1.9;
  }
  p { margin: 0 0 14px; padding: 8px 12px; border-radius: 4px; }
  figure { margin: 18px 0; }
  img { max-width: 100%; }
  ${surfaceRules}`;

  // 8. 序列化正文子树
  const bodyEl = findElements(tree, (el) => el.tag === 'body')[0];
  const bodyHtml = bodyEl ? bodyEl.children.map(serialize).join('\n') : serialize(tree);

  const output = `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>${escapeText(sourceTitle)} · 公开节选</title>
<style>
${generatedCss}
</style>
</head>
<body>
${bodyHtml}
</body>
</html>
`;

  // 9. 防御性终检：序列化结果中不得出现内部地址或任何 url(
  for (const re of config.internalPatterns) {
    const m = output.match(re);
    if (m) violations.push(`序列化结果仍含内部地址特征: ${m[0]}`);
  }
  if (/url\s*\(/i.test(output)) violations.push('序列化结果仍含 url() 背景引用');
  if (/background-image/i.test(output)) violations.push('序列化结果仍含 background-image 声明');

  // 段落 24–37 的底色循环报告
  const paragraphMap = new Map(
    blockSeq.filter((b) => b.tag === 'p').map((b, i) => [i + 1, b]),
  );

  return {
    html: output,
    report: {
      title: sourceTitle,
      totalBlocks: blockSeq.length,
      usedSurfaces: [...usedSurfaces],
      matchedPaperRuleCount: usedSurfaces.size,
      totalPaperRules: config.approvedColors.length,
      removedUrls,
      violations,
      blockSeq,
      paragraph: (n) => paragraphMap.get(n) || null,
    },
  };
}

/** 供测试复用：在任意文本中扫描内部地址特征 */
export function scanForInternalReferences(text, config = DEFAULT_CONFIG) {
  const hits = [];
  for (const re of config.internalPatterns) {
    const globalRe = new RegExp(re.source, re.flags.includes('g') ? re.flags : re.flags + 'g');
    let m;
    while ((m = globalRe.exec(text)) !== null) hits.push(m[0]);
  }
  return hits;
}
