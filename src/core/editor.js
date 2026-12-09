/**
 * editor.js — 私人编辑者标记的识别、清除与残留扫描（防御性数据最小化）。
 *
 * 三类必须从节选导出中移除的东西：
 *  A. 私人编辑者标签元素：<editor-note>、<editor:...> 等自定义标签，
 *     以及带 editor-mark / editor-marker / editor-tag 类名的纯标记元素
 *     （整元素移除，包括其内部任何编号文本）。
 *  B. 编辑者属性：data-editor-id / data-editor-number / data-editor-name、
 *     editor-id 等；普通内容元素（如 <p data-editor-id="ED-07">）保留元素本身，
 *     只剥离属性。id 属性若值本身是编辑者编号（如 id="editor-note-3"）也剥离。
 *  C. 编辑者注释与混在正文文本节点里的编号模式（如 【编辑者编号：10】、ED-07）。
 *
 * 注意：本模块的纯字符串函数不依赖 DOM，可在 Node 测试中直接验证；
 * stripEditorTree / inventoryEditorArtifacts 只在浏览器环境调用。
 */

/** 私人编辑者自定义标签名（editor-note、editor:note、editor 等）。 */
export function isEditorTagName(tagName) {
  return /^editor(?:[-:]|$)/i.test(String(tagName || '').toLowerCase());
}

/** 编辑者标记类名（元素本身就是标记，应整元素删除）。 */
export function isEditorMarkerClass(className) {
  return /(?:^|\s)editor-(?:mark|marker|tag|note|label)(?:\s|$)/i.test(String(className || ''));
}

/** 元素是否为“整元素移除”的编辑者标记。 */
export function isEditorMarkerElement(el) {
  if (!el || el.nodeType !== 1) return false;
  if (isEditorTagName(el.tagName)) return true;
  const cls = typeof el.className === 'string' ? el.className : '';
  return isEditorMarkerClass(cls);
}

const EDITOR_ATTR_EXACT = new Set([
  'data-editor-id',
  'data-editor-number',
  'data-editor-name',
  'data-editor',
  'editor-id',
  'editor-number',
  'editor-name',
  'editor-note-id',
]);

/** 编号值特征（用于 id 等通用属性的边界判断）。 */
export const EDITOR_ID_VALUE_RE = /(?:^|[\s-_:])(?:ed(?:itor)?[-\s_]?)?\d{2,}(?:$|[\s-_:])|编辑者\s*(?:编号|号码|号)?\s*[:：]?\s*\d+/i;

/** 判断某个属性是否属于必须剥离的编辑者属性。 */
export function isEditorAttribute(name, value) {
  const n = String(name || '').toLowerCase();
  if (EDITOR_ATTR_EXACT.has(n)) return true;
  if (/^data-editor(?:[-_][a-z0-9-]*)?$/.test(n)) return true;
  if (/^editor[-_][a-z0-9-]+$/.test(n)) return true;
  if (n === 'id' && value !== null && value !== undefined && EDITOR_ID_VALUE_RE.test(String(value))) {
    return true;
  }
  return false;
}

/**
 * 正文文本节点中的编辑者编号擦洗规则（保守：只匹配带明确编辑者特征的编号）。
 * 顺序很重要：先删带括号的整块，再删中文编号，再删拉丁编号。
 */
const TEXT_SCRUB_PATTERNS = [
  /【\s*编辑者[^】]*\d+[^】]*】/g,
  /编辑者\s*(?:编号|号码|号)?\s*[：:]?\s*\d{1,}\s*号?/g,
  /\bEDITOR[-_ ]?\d{2,}\b/gi,
  /\bED[-_ ]?\d{2,}\b/gi,
  /\beditor[\s-_:]*(?:id|number|no|num)?[：:]?\s*\d{2,}\b/gi,
];

/** 擦洗一段文本中的编辑者编号；不触碰普通多语言正文。 */
export function scrubEditorText(text) {
  if (text === null || text === undefined) return text;
  let out = String(text);
  for (const re of TEXT_SCRUB_PATTERNS) {
    out = out.replace(re, '');
  }
  // 移除标记后可能留下连续空格或首尾空白，折叠并修剪（不影响分词与归一化文本比对）。
  return out.replace(/[ \t]{2,}/g, ' ').trim();
}

/**
 * 残留扫描规则：对序列化后的 HTML 或纯文本执行，返回所有命中。
 * 每条规则带独立正则，便于测试断言具体命中类型。
 */
export const RESIDUE_RULES = [
  ['editor-tag', /<\/?editor(?:[-:][^>\s]*)?[\s>]/gi],
  ['editor-data-attr', /data-editor[a-z0-9-]*/gi],
  ['editor-attr-name', /\beditor[-_](?:id|number|name|no|note)\b/gi],
  ['html-comment', /<!--[\s\S]*?-->/g],
  ['ed-id', /\bED[-_ ]?\d{2,}\b/gi],
  ['editor-id-text', /\beditor[\s-_:]*(?:id|number|no|num)?[：:]?\s*\d{2,}\b/gi],
  ['editor-cn-number', /编辑者\s*(?:编号|号码|号)?\s*[：:]?\s*\d+/g],
  ['editor-cn-bracket', /【[^】]*编辑者[^】]*\d+[^】]*】/g],
];

/**
 * 扫描内容中的编辑者残留。
 * @param {string} content HTML 字符串或纯文本
 * @returns {Array<{rule:string, match:string}>} 空数组表示干净
 */
export function scanResidue(content) {
  const findings = [];
  if (!content) return findings;
  const source = String(content);
  for (const [rule, pattern] of RESIDUE_RULES) {
    const re = new RegExp(pattern.source, pattern.flags);
    let m;
    let hits = 0;
    while ((m = re.exec(source)) !== null) {
      findings.push({ rule, match: m[0].slice(0, 160) });
      hits += 1;
      if (hits >= 50) break; // 防御性上限，避免异常输入造成报告膨胀
      if (re.lastIndex === m.index) re.lastIndex += 1;
    }
  }
  return findings;
}

/**
 * 在克隆出来的节选根节点上执行编辑者清除（原地修改并返回根节点）。
 * 顺序：删标记元素 → 剥编辑属性 → 删全部注释（注释是私有信息通道，节选不携带）
 *       → 擦洗文本节点编号。
 * 仅在浏览器/DOM 环境调用。
 * @param {Element} root 通常是克隆的 <p>；若根本身是编辑标签则移除并返回 null
 * @returns {Element|null}
 */
export function stripEditorTree(root) {
  if (!root || root.nodeType !== 1) return root;

  // 1. 整元素移除私人编辑标签 / 标记类元素（先收集，避免遍历时变动 DOM）。
  const markerEls = Array.from(root.querySelectorAll('*')).filter(isEditorMarkerElement);
  const rootIsMarker = isEditorMarkerElement(root);
  for (const el of markerEls) el.remove();
  if (rootIsMarker) {
    root.remove();
    return null;
  }

  // 2. 剥离所有元素上的编辑者属性（保留普通元素与语言属性）。
  const allElements = [root, ...Array.from(root.querySelectorAll('*'))];
  for (const el of allElements) {
    if (el.nodeType !== 1) continue;
    for (const attr of Array.from(el.attributes)) {
      if (isEditorAttribute(attr.name, attr.value)) {
        el.removeAttribute(attr.name);
      }
    }
  }

  // 3. 删除全部 HTML 注释。
  const commentWalker = document.createTreeWalker(root, NodeFilter.SHOW_COMMENT);
  const comments = [];
  let node;
  while ((node = commentWalker.nextNode())) comments.push(node);
  for (const c of comments) c.remove();

  // 4. 擦洗文本节点中的编辑者编号。
  const textWalker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const textNodes = [];
  while ((node = textWalker.nextNode())) textNodes.push(node);
  for (const t of textNodes) {
    const cleaned = scrubEditorText(t.nodeValue);
    if (cleaned !== t.nodeValue) t.nodeValue = cleaned;
  }

  return root;
}

/**
 * 清点原始页面中的编辑者标记（用于 UI 展示与测试断言，不修改 DOM）。
 */
export function inventoryEditorArtifacts(root) {
  const markerElements = Array.from(root.querySelectorAll('*')).filter(isEditorMarkerElement);
  let editorAttrs = 0;
  const samples = new Set();
  root.querySelectorAll('*').forEach((el) => {
    for (const attr of Array.from(el.attributes)) {
      if (isEditorAttribute(attr.name, attr.value)) {
        editorAttrs += 1;
        if (samples.size < 12) samples.add(`${attr.name}="${attr.value}"`);
      }
    }
  });
  const commentWalker = document.createTreeWalker(root, NodeFilter.SHOW_COMMENT);
  let comments = 0;
  while (commentWalker.nextNode()) comments += 1;
  const rawScan = scanResidue(root.outerHTML || '');
  const byRule = {};
  for (const f of rawScan) byRule[f.rule] = (byRule[f.rule] || 0) + 1;
  return {
    markerElements: markerElements.length,
    editorAttrs,
    comments,
    residueHits: rawScan.length,
    byRule,
    samples: Array.from(samples),
  };
}
