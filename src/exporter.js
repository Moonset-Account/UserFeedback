// src/exporter.js
// 核心转换：带多份注释的合成 MathML -> 可公开节选 HTML。
//
// 不变量（由 tests/ 与浏览器核验页共同验证）：
//  1. 保留原始 <mfrac><mn>分子</mn><mn>分母</mn></mfrac>，浏览器据此真实排版上下分式；
//  2. 每式的替代说明文本【逐式取自该式自己的所选读法注释】，绝不按分子模板回填；
//  3. 相同读法全局去重，整页只生成“不同读法数量”份独立说明节点
//     （题面域内分子仅 1/2/3、分母恒为 4，故 24/37 混排时最多 3 份）；
//  4. 每个 <math> 仅通过 aria-describedby 指向自己读法对应的共享说明 id；
//  5. 输出源码只含所选读法：删除 semantics 内全部注释，内部校勘备注（含金丝雀标记）
//     以及未选中的另一种读法都不会出现在 documentHtml / bodyHtml 中；
//  6. 生成的属性与文本全部经过转义，注释内容不会被注入为标记。

import {
  parseXml,
  findAll,
  findFirst,
  trimmedText,
  getAttr,
  escapeText,
  escapeAttr,
} from './xml-lite.js';
import { ENCODING, ROLE, INTERNAL_MARKER_TOKENS } from './samples.js';

export const READING_MODES = Object.freeze({
  typographic: { key: 'typographic', label: '排版读法', example: '1/4' },
  plain: { key: 'plain', label: '纯文本读法', example: '1 of 4' },
});

const INTERNAL_HINT = /internal|collation|校勘/i;
const TYPO_HINT = /typographic|typeset|排版|reading[-_]?t(?:ype)?\b/i;
const PLAIN_HINT = /plain|text\/plain|纯文本|reading[-_]?p\b/i;
const TYPO_CONTENT = /^\s*\d+\s*\/\s*\d+\s*$/;
const PLAIN_CONTENT = /^\s*\d+\s+of\s+\d+\s*$/i;

/**
 * 判断一条 annotation 属于哪一类。
 * 优先级：data-role -> encoding 关键字 -> 内容形状兜底。
 * 返回 'typographic' | 'plain' | 'internal' | null。
 */
export function classifyAnnotation(annotation) {
  const role = getAttr(annotation, 'data-role', '').toLowerCase();
  if (role) {
    if (role.includes('internal') || role.includes('collation')) return 'internal';
    if (role.includes('typographic') || role.includes('typeset')) return 'typographic';
    if (role.includes('plain')) return 'plain';
  }

  const encoding = getAttr(annotation, 'encoding', '').toLowerCase();
  if (encoding) {
    if (INTERNAL_HINT.test(encoding)) return 'internal';
    if (TYPO_HINT.test(encoding)) return 'typographic';
    // 注意：合成样例的纯文本编码是 text/x-synthetic-reading-plain，
    // 已被 PLAIN_HINT 的 plain 命中；标准 text/plain 也在此兜底。
    if (PLAIN_HINT.test(encoding)) return 'plain';
  }

  const content = trimmedText(annotation);
  if (INTERNAL_MARKER_TOKENS.some((token) => content.includes(token))) return 'internal';
  if (TYPO_CONTENT.test(content)) return 'typographic';
  if (PLAIN_CONTENT.test(content)) return 'plain';
  return null;
}

/** 从 mfrac 节点提取分子/分母文本（取前两个 mn；兼容 mrow 包裹的简单情形）。 */
export function extractFraction(mfrac) {
  const mns = findAll(mfrac, 'mn');
  let numNode = mns[0] || findFirst(mfrac, 'mrow');
  let denNode = mns[1];
  if (!denNode) {
    // 退化情形：mfrac > mrow(mn 分子) + mn 分母 等结构。
    const rows = (mfrac.children || []).filter((c) => c.type === 'element');
    if (rows.length >= 2) {
      numNode = findFirst(rows[0], 'mn') || rows[0];
      denNode = findFirst(rows[1], 'mn') || rows[1];
    }
  }
  return {
    num: trimmedText(numNode),
    den: trimmedText(denNode),
  };
}

function descriptionId(mode, ordinal) {
  return `pex-desc-${mode === 'plain' ? 'p' : 't'}-${ordinal}`;
}

const STYLESHEET = `
  .pex-excerpt { font-family: "PingFang SC", "Hiragino Sans GB", "Noto Sans CJK SC", system-ui, sans-serif; color: #1f2328; line-height: 1.7; }
  .pex-excerpt .pex-intro { margin: 0 0 1rem; color: #57606a; font-size: .95rem; }
  .pex-formula { display: inline-flex; align-items: center; justify-content: center; min-width: 7.5rem; margin: .35rem .5rem; padding: .35rem .75rem; border: 1px solid #d0d7de; border-radius: .6rem; background: #fff; vertical-align: middle; }
  math.pex-frac { font-size: 1.9rem; line-height: 1; }
  math.pex-frac mfrac { padding: .1em .25em; }
  .pex-alt-registry { margin: 1.25rem 0 0; padding: .75rem 1rem; border-top: 1px dashed #d0d7de; }
  /* 替代说明对屏幕阅读器与跨元素引用解析可用，但视觉上不干扰公开版面 */
  .pex-alt { position: absolute !important; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0 0 0 0); clip-path: inset(50%); white-space: nowrap; border: 0; }
  .pex-meta { margin-top: 1rem; font-size: .8rem; color: #8c959f; }
`;

/**
 * 执行导出。
 * @param {string} sourceXml 合成 MathML 源文档（XML 字符串）
 * @param {{mode?: 'typographic'|'plain', title?: string, sampleId?: string}} [options]
 * @returns {object} 结构化导出结果
 */
export function exportExcerpt(sourceXml, options = {}) {
  const mode = options.mode === 'plain' ? 'plain' : 'typographic';
  const modeInfo = READING_MODES[mode];

  const doc = parseXml(sourceXml);
  const mathElements = findAll(doc, 'math');

  /** @type {Array<object>} */
  const formulas = [];
  /** @type {Map<string, {id:string,text:string,count:number}>} */
  const registry = new Map();
  const errors = [];
  const warnings = [];
  let skippedMath = 0;

  mathElements.forEach((math, index) => {
    const seq = Number(getAttr(math, 'data-seq', String(index)));
    const id = getAttr(math, 'data-formula-id', '') || `f${String(index + 1).padStart(3, '0')}`;

    const mfrac = findFirst(math, 'mfrac');
    if (!mfrac) {
      skippedMath += 1;
      errors.push({ code: 'NO_MFRAC', formulaId: id, message: `第 ${index + 1} 个 <math> 中未找到 mfrac，已跳过` });
      return;
    }
    const { num, den } = extractFraction(mfrac);
    if (!num || !den) {
      errors.push({ code: 'EMPTY_FRACTION', formulaId: id, message: `公式 ${id} 的分子或分母为空` });
    }

    const annotations = findAll(math, 'annotation');
    /** @type {Record<string, object|null>} */
    const byKind = { typographic: null, plain: null, internal: null };
    annotations.forEach((ann) => {
      const kind = classifyAnnotation(ann);
      if (kind && !byKind[kind]) byKind[kind] = ann;
    });

    const selectedAnn = byKind[mode];
    const reading = selectedAnn ? trimmedText(selectedAnn) : '';
    if (!reading) {
      errors.push({
        code: 'MISSING_SELECTED_READING',
        formulaId: id,
        mode,
        message: `公式 ${id} 缺少${modeInfo.label}注释（mode=${mode}）`,
      });
    }

    const internalNote = byKind.internal ? trimmedText(byKind.internal) : '';
    if (!internalNote) {
      warnings.push({ code: 'NO_INTERNAL_NOTE', formulaId: id, message: `公式 ${id} 没有内部校勘备注` });
    }

    // 以“该式自己的所选读法原文”为去重键：即使分子与读法被调换/不一致，
    // 关联仍然逐式正确。
    let desc = reading ? registry.get(reading) : null;
    if (reading && !desc) {
      desc = { id: descriptionId(mode, registry.size + 1), text: reading, count: 0 };
      registry.set(reading, desc);
    }
    if (desc) desc.count += 1;

    const mathHtml = [
      `<math class="pex-frac"`,
      `       data-formula-id="${escapeAttr(id)}"`,
      desc ? `       aria-describedby="${escapeAttr(desc.id)}"` : '',
      `>`,
      `  <mfrac>`,
      `    <mn>${escapeText(num)}</mn>`,
      `    <mn>${escapeText(den)}</mn>`,
      `  </mfrac>`,
      `</math>`,
    ].filter((line) => line !== '').join('\n');

    formulas.push({
      id,
      seq: Number.isFinite(seq) ? seq : index,
      index,
      num,
      den,
      mode,
      reading,
      hasSelectedAnnotation: Boolean(selectedAnn),
      hasInternalNote: Boolean(internalNote),
      internalNote, // 仅保留在结构化结果中供核验；绝不写入 HTML
      descriptionId: desc ? desc.id : null,
      mathHtml,
    });
  });

  const descriptions = [...registry.values()].map((d) => ({ ...d }));

  const formulaBlocks = formulas.map((f) => [
    `    <div class="pex-formula" data-formula-id="${escapeAttr(f.id)}">`,
    `      ${f.mathHtml.replace(/\n/g, '\n      ')}`,
    `    </div>`,
  ].join('\n')).join('\n');

  const descriptionNodes = descriptions.map((d) => [
    `    <p class="pex-alt" id="${escapeAttr(d.id)}"`,
    `       data-pex-reading-mode="${escapeAttr(mode)}"`,
    `       data-pex-ref-count="${d.count}">${escapeText(d.text)}</p>`,
  ].join('\n')).join('\n');

  const sampleId = escapeAttr(options.sampleId || 'synthetic');
  const docTitle = escapeText(options.title || 'MathML 公开节选');

  const bodyHtml = [
    `<main class="pex-excerpt"`,
    `      data-reading-mode="${escapeAttr(mode)}"`,
    `      data-sample-id="${sampleId}"`,
    `      data-formula-count="${formulas.length}"`,
    `      data-description-count="${descriptions.length}">`,
    `  <p class="pex-intro">公开节选 · 阅读方式：${modeInfo.label}（${escapeText(modeInfo.example)}）。分式由浏览器按 MathML 真实排版。</p>`,
    formulaBlocks,
    `  <section class="pex-alt-registry" data-pex-alt-registry>`,
    descriptionNodes,
    `  </section>`,
    `  <p class="pex-meta">本页由本地合成 MathML 样例导出；源文档中的编辑批注与另一种读法均未纳入本公开稿。</p>`,
    `</main>`,
  ].join('\n');

  const documentHtml = [
    '<!doctype html>',
    '<html lang="zh-CN">',
    '<head>',
    '  <meta charset="utf-8">',
    '  <meta name="viewport" content="width=device-width, initial-scale=1">',
    `  <title>${docTitle}</title>`,
    '  <style>',
    STYLESHEET.trim(),
    '  </style>',
    '</head>',
    '<body>',
    bodyHtml,
    '</body>',
    '</html>',
    '',
  ].join('\n');

  return {
    ok: errors.length === 0,
    mode,
    modeLabel: modeInfo.label,
    sampleId,
    formulas,
    descriptions,
    errors,
    warnings,
    skippedMath,
    bodyHtml,
    documentHtml,
    stats: {
      mathCountInSource: mathElements.length,
      formulaCount: formulas.length,
      descriptionCount: descriptions.length,
      documentBytes: new TextEncoder().encode(documentHtml).length,
    },
  };
}

/** 供核验：汇总输出源码中出现的禁用词（内部校勘字样/金丝雀）。 */
export function findForbiddenTokens(html, tokens = INTERNAL_MARKER_TOKENS) {
  const hits = [];
  for (const token of tokens) {
    if (html.includes(token)) hits.push(token);
  }
  return hits;
}
