/**
 * exporter.js — 浏览器真实 DOM 上的节选导出与逐词核验流水线。
 *
 * 修复思路（对应题面缺陷“阿拉伯语段落摘出后词变成从左至右”）：
 * 朴素导出只取 <p> 的 innerHTML，原页语境容器（section[lang=ar][dir=rtl]）
 * 不会被带走，节选在中立文档中丢失有效语言与方向。修复版在清除编辑者标记后，
 * 把段落“原位置”解析出的有效 lang/dir 显式盖到导出的每个 <p> 上——
 * 不复制任何祖先容器，因此祖先上的私人编辑标签/属性也不可能被一起复制。
 * 行内 <span lang/dir> 原样克隆，个别词的语言切换继续生效。
 */

import {
  effectiveLangFromChain,
  directionFromChain,
  tokenizeText,
  readingFor,
  normalizeText,
  summarizeTokens,
} from './langdir.js';
import { stripEditorTree, scanResidue, inventoryEditorArtifacts } from './editor.js';

const EXPORT_CSS = `
  :root { color-scheme: light; }
  body { margin: 0; padding: 24px; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Naskh Arabic", "Geeza Pro", Arial, sans-serif; line-height: 1.9; color: #1f2937; background: #ffffff; }
  p[data-pid] { position: relative; margin: 0 0 1.1em; padding: 0 0.4em; font-size: 17px; }
  p[data-pid][lang="ar"] { font-family: "Noto Naskh Arabic", "Geeza Pro", "Traditional Arabic", "Times New Roman", serif; font-size: 20px; line-height: 2.1; }
  code { background: #eef2ff; border-radius: 4px; padding: 0 4px; font-size: .9em; }
  .excerpt-meta { color: #6b7280; font-size: 12px; margin: 0 0 16px; }
`;

/** 页面中全部 32 个带 pid 的段落（按文档顺序）。 */
export function getParagraphs(root) {
  return Array.from(root.querySelectorAll('p[data-pid]'));
}

/** 清点原始样例页中的编辑者标记（UI 用）。 */
export function inspectSource(root) {
  return inventoryEditorArtifacts(root);
}

function attrMap(el) {
  return { lang: el.getAttribute('lang'), dir: el.getAttribute('dir') };
}

/**
 * 元素自身 + 全部祖先的属性链（最近在前）。
 * 传入文本节点时从其父元素开始。
 */
export function chainFor(node) {
  const chain = [];
  let el = node && node.nodeType === 1 ? node : (node && node.parentElement) || null;
  while (el && el.nodeType === 1) {
    chain.push(attrMap(el));
    el = el.parentElement;
  }
  return chain;
}

/** 解析某个元素（通常是 <p>）在原位置的基础有效语言与方向。 */
export function resolveParagraphContext(pEl) {
  const chain = chainFor(pEl);
  const lang = effectiveLangFromChain(chain);
  const dir = directionFromChain(chain, lang);
  return { lang, dir };
}

/**
 * 收集根节点内全部可见词元及其有效语言/方向/读音。
 * @param {Element|DocumentFragment} root
 * @param {Record<string,string>|null} readingTable
 */
export function collectTokens(root, readingTable = null) {
  const tokens = [];
  if (typeof document === 'undefined') return tokens;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode(n) {
      return n.nodeValue && n.nodeValue.trim() !== ''
        ? NodeFilter.FILTER_ACCEPT
        : NodeFilter.FILTER_REJECT;
    },
  });
  let textNode;
  let order = 0;
  while ((textNode = walker.nextNode())) {
    const chain = chainFor(textNode);
    const lang = effectiveLangFromChain(chain);
    const dir = directionFromChain(chain, lang);
    for (const t of tokenizeText(textNode.nodeValue)) {
      tokens.push({
        order: order++,
        text: t.text,
        lang,
        dir,
        reading: readingTable ? readingFor(readingTable, lang, t.text) : null,
      });
    }
  }
  return tokens;
}

/** 生成可独立打开的导出 HTML 文档（每段自带 lang/dir，不依赖外层）。 */
export function buildExportDocument(fragmentHtml, { title = '多语言节选导出（已核验）' } = {}) {
  return `<!doctype html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${title}</title>
<style>${EXPORT_CSS}</style>
</head>
<body>
<p class="excerpt-meta" data-export-meta="synthetic">本文件由本地核验台生成；全部内容为随题合成样例；每段已显式携带有效 lang/dir。</p>
${fragmentHtml}
</body>
</html>
`;
}

/**
 * 导出节选。
 * @param {Element} sourceRoot 原页根（#sample-page）
 * @param {Element[]} selectedParagraphs 选中的 <p data-pid>（任意顺序，按文档序输出）
 * @param {{mode?:'preserve'|'naive'}} options preserve=修复版（盖写有效 lang/dir）；
 *        naive=朴素 innerHTML 式导出（只清编辑标记、不补语境，用于复现题面缺陷）
 * @returns {{mode:string, items:Array, fragmentHtml:string, documentHtml:string}}
 */
export function exportExcerpt(sourceRoot, selectedParagraphs, options = {}) {
  const mode = options.mode === 'naive' ? 'naive' : 'preserve';
  const ordered = sortByDocumentOrder(sourceRoot, selectedParagraphs);

  const items = ordered.map((p) => {
    const pid = p.getAttribute('data-pid');
    const originalCtx = resolveParagraphContext(p);

    // 深拷贝后在副本上清除编辑者标记；原页 DOM 不被修改。
    const clone = p.cloneNode(true);
    stripEditorTree(clone);

    if (mode === 'preserve') {
      // 关键修复：把原位置解析出的有效语言/方向显式物化到导出段落上。
      clone.setAttribute('lang', originalCtx.lang);
      clone.setAttribute('dir', originalCtx.dir);
    }
    // naive 模式故意不盖写，复现“语境容器丢失”的缺陷。

    return { pid, ctx: originalCtx, element: clone, html: clone.outerHTML };
  });

  const fragmentHtml = items.map((i) => i.html).join('\n');
  const documentHtml = buildExportDocument(fragmentHtml, {
    title: mode === 'naive' ? '朴素导出（丢失语境复现）' : '多语言节选导出（已核验）',
  });
  return { mode, items, fragmentHtml, documentHtml };
}

function sortByDocumentOrder(root, nodes) {
  const arr = Array.from(nodes);
  const all = getParagraphs(root);
  const rank = new Map(all.map((p, i) => [p, i]));
  return arr.sort((a, b) => (rank.get(a) ?? Number.MAX_SAFE_INTEGER) - (rank.get(b) ?? Number.MAX_SAFE_INTEGER));
}

/** 从导出的片段 HTML 重新解析出隔离文档（不含应用自身的 html lang 继承）。 */
function parseExportRoot(fragmentHtml) {
  const doc = new DOMParser().parseFromString(
    `<div id="verify-export-root">${fragmentHtml}</div>`,
    'text/html',
  );
  return doc.getElementById('verify-export-root');
}

/**
 * 逐词核验：以“原位置清洗 + 语境物化”后的段落为期望，与导出文件重新解析的结果比对。
 * @returns {object} report
 */
export function verifyExcerpt(sourceRoot, selectedParagraphs, exportResult, readingTable = null) {
  const ordered = sortByDocumentOrder(sourceRoot, selectedParagraphs);
  const exportRoot = parseExportRoot(exportResult.fragmentHtml);
  const exportPs = Array.from(exportRoot.querySelectorAll('p[data-pid]'));
  const exportByPid = new Map(exportPs.map((p) => [p.getAttribute('data-pid'), p]));

  const paragraphs = ordered.map((sp) => {
    const pid = sp.getAttribute('data-pid');
    const expectedCtx = resolveParagraphContext(sp);

    // 期望侧：清洗副本 + 同样物化原位置语境（代表“节选应当携带的内容”）。
    const expectedClone = sp.cloneNode(true);
    stripEditorTree(expectedClone);
    expectedClone.setAttribute('lang', expectedCtx.lang);
    expectedClone.setAttribute('dir', expectedCtx.dir);
    const expectedTokens = collectTokens(expectedClone, readingTable);

    const exportedP = exportByPid.get(pid) || null;
    const actualCtx = exportedP ? resolveParagraphContext(exportedP) : { lang: 'MISSING', dir: 'MISSING' };
    const actualTokens = exportedP ? collectTokens(exportedP, readingTable) : [];

    const expectedText = normalizeText(expectedClone.textContent);
    const actualText = normalizeText(exportedP ? exportedP.textContent : '');
    const textMatch = expectedText === actualText;

    const n = Math.max(expectedTokens.length, actualTokens.length);
    const checks = [];
    for (let k = 0; k < n; k += 1) {
      const e = expectedTokens[k];
      const a = actualTokens[k];
      const readingOk = (e ? e.reading : null) === (a ? a.reading : null);
      const ok = !!(e && a)
        && e.text === a.text
        && e.lang === a.lang
        && e.dir === a.dir
        && readingOk;
      checks.push({
        index: k,
        text: e ? e.text : (a ? a.text : ''),
        expectedLang: e ? e.lang : null,
        actualLang: a ? a.lang : null,
        expectedDir: e ? e.dir : null,
        actualDir: a ? a.dir : null,
        expectedReading: e ? e.reading : null,
        actualReading: a ? a.reading : null,
        ok,
      });
    }

    const mismatches = checks.filter((c) => !c.ok);
    return {
      pid,
      expectedCtx,
      actualCtx,
      textMatch,
      expectedText,
      actualText,
      expectedCount: expectedTokens.length,
      actualCount: actualTokens.length,
      checks,
      mismatches,
    };
  });

  const residue = scanResidue(exportResult.fragmentHtml);
  const allChecks = paragraphs.flatMap((p) => p.checks);
  const langMismatches = allChecks.filter((c) => c.expectedLang !== c.actualLang);
  const dirMismatches = allChecks.filter((c) => c.expectedDir !== c.actualDir);
  const readingMismatches = allChecks.filter((c) => c.expectedReading !== c.actualReading);
  const tokenStats = summarizeTokens(allChecks.map((c) => ({ lang: c.actualLang || 'und', dir: c.actualDir || 'ltr', reading: c.actualReading })));

  const pass = paragraphs.length === ordered.length
    && exportPs.length === ordered.length
    && paragraphs.every((p) => p.textMatch && p.mismatches.length === 0)
    && residue.length === 0;

  return {
    mode: exportResult.mode,
    pass,
    paragraphs,
    residue,
    totals: {
      paragraphs: paragraphs.length,
      exportedParagraphs: exportPs.length,
      tokens: allChecks.length,
      langMismatches: langMismatches.length,
      dirMismatches: dirMismatches.length,
      readingMismatches: readingMismatches.length,
      textMismatches: paragraphs.filter((p) => !p.textMatch).length,
      residueFindings: residue.length,
      byLang: tokenStats.byLang,
      byDir: tokenStats.byDir,
      readingMissing: tokenStats.readingMissing,
    },
  };
}

/** 一次性完成导出+核验并附带耗时（供 UI 与性能观察）。 */
export function runPipeline(sourceRoot, selectedParagraphs, readingTable, mode = 'preserve') {
  const t0 = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
  const exportResult = exportExcerpt(sourceRoot, selectedParagraphs, { mode });
  const report = verifyExcerpt(sourceRoot, selectedParagraphs, exportResult, readingTable);
  const t1 = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
  return { exportResult, report, elapsedMs: Math.round((t1 - t0) * 100) / 100 };
}
