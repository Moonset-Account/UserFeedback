// export-core.js — 公开打印 HTML 的唯一构建入口与导出核验流程（零依赖，浏览器 / Node 共用）
//
// 修复思路（针对题面缺陷）：
//   旧实现直接序列化屏幕 DOM（documentElement.outerHTML / 克隆整页），
//   于是 @media print 仅“视觉隐藏”的内部批注、隐藏补充区、<template> 与 HTML 注释里的
//   私密标记仍作为可恢复字节进入导出 HTML。
//   本实现改为“按已批准状态从数据模型重建公开文档”：
//     1. 只取 status === 'approved' 的批注；internal 组及其 privateMarker 根本不进入字符串；
//     2. 不序列化屏幕外壳、核验面板、<template>、<script>、HTML 注释与 data-* 私有属性；
//     3. 正文 runs 重新转义并输出 <strong>/<em>，段落顺序与署名行逐字保留；
//     4. 构建后用 markers.scanOutboundBytes 对完整字节做 fail-closed 扫描，不干净即抛错。
//   另外提供 sanitizeDomClone()，用于浏览器测试中验证“即使走 DOM 克隆净化路线”也能清零。

import { scanOutboundBytes, assertPublicBytesClean } from './markers.js';

/** HTML 文本转义（内容均为合成数据；仍统一转义，保证结构可靠）。 */
export function escapeHtml(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/** 将 inline runs 渲染为 HTML；strong/em 原样对应正文强调。 */
export function renderInlineRuns(runs) {
  return (runs ?? [])
    .map((run) => {
      const text = escapeHtml(run.v);
      if (run.t === 'strong') return `<strong>${text}</strong>`;
      if (run.t === 'em') return `<em>${text}</em>`;
      return text;
    })
    .join('');
}

/** 段落纯文本（测试用于顺序与内容比对）。 */
export function paragraphPlainText(paragraph) {
  return (paragraph.runs ?? []).map((r) => r.v ?? '').join('');
}

export function isApprovedGroup(group) {
  return group && group.status === 'approved';
}

// 公开打印稿自带的简洁打印样式（内联，单文件可分发；不含任何私密词面）。
const PUBLIC_STYLE = `
  :root { color-scheme: light; }
  * { box-sizing: border-box; }
  html, body { margin: 0; padding: 0; background: #ffffff; color: #1f2329; }
  body { font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif; font-size: 15px; line-height: 1.75; }
  .sheet { max-width: 760px; margin: 0 auto; padding: 40px 44px 56px; }
  .sheet-header { border-bottom: 2px solid #3370ff; padding-bottom: 18px; margin-bottom: 24px; }
  .sheet-kicker { margin: 0 0 8px; font-size: 12px; letter-spacing: 0.08em; color: #646a73; }
  .sheet-title { margin: 0 0 10px; font-size: 26px; line-height: 1.35; font-weight: 700; }
  .sheet-meta { margin: 0; font-size: 12.5px; color: #646a73; }
  .body-paragraph { margin: 0 0 14px; text-align: justify; }
  .body-paragraph strong { font-weight: 700; }
  .body-paragraph em { font-style: italic; }
  .body-signatures { margin: 22px 0 8px; padding: 14px 16px; background: #f7f8fa; border-left: 3px solid #3370ff; border-radius: 4px; }
  .sign-line { margin: 6px 0; font-size: 13.5px; color: #1f2329; }
  .comments-section { margin-top: 30px; }
  .comments-heading { font-size: 19px; margin: 0 0 4px; }
  .comments-note { margin: 0 0 16px; font-size: 12.5px; color: #646a73; }
  .comment-list { list-style: none; margin: 0; padding: 0; counter-reset: comment; }
  .comment { margin: 0 0 14px; padding: 14px 16px; border: 1px solid #e5e6eb; border-radius: 8px; break-inside: avoid; page-break-inside: avoid; }
  .comment-head { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: 8px; }
  .comment-id { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; background: #eef3ff; color: #245bdb; border-radius: 4px; padding: 2px 7px; }
  .comment-badge { font-size: 12px; font-weight: 600; color: #1a7f37; background: #e8f5e9; border: 1px solid #b7dfbd; border-radius: 999px; padding: 1px 10px; }
  .comment-anchor { font-size: 12.5px; color: #646a73; }
  .comment-anchor::before { content: "锚点 · "; }
  .comment-body { margin: 0 0 10px; }
  .comment-sign { margin: 0; font-size: 13px; color: #1f2329; }
  .comment-sign .sig-name { font-weight: 700; }
  .comment-sign .sig-role, .comment-sign .sig-date { color: #646a73; }
  .empty-state { padding: 18px; border: 1px dashed #c9cdd4; border-radius: 8px; color: #646a73; text-align: center; }
  .sheet-footer { margin-top: 28px; padding-top: 14px; border-top: 1px solid #e5e6eb; font-size: 12px; color: #8f959e; }
  @media print {
    body { font-size: 12pt; }
    .sheet { max-width: none; padding: 0; }
    .comment { border-color: #bbb; }
    a { color: inherit; text-decoration: none; }
  }
  @page { margin: 18mm 16mm; }
`;

function renderApprovedComment(group) {
  return [
    '        <li class="comment"',
    `            data-annotation-id="${escapeHtml(group.id)}"`,
    `            data-status="approved">`,
    '          <div class="comment-head">',
    `            <span class="comment-id">${escapeHtml(group.id)}</span>`,
    '            <span class="comment-badge">已批准</span>',
    `            <span class="comment-anchor">${escapeHtml(group.anchor)}</span>`,
    '          </div>',
    `          <p class="comment-body">${escapeHtml(group.body)}</p>`,
    '          <p class="comment-sign">',
    `            <span class="sig-name">署名：${escapeHtml(group.signature)}</span>`,
    `            <span class="sig-role">（${escapeHtml(group.authorRole)}）</span>`,
    `            <span class="sig-date">${escapeHtml(group.signedAt)}</span>`,
    '          </p>',
    '        </li>',
  ].join('\n');
}

/**
 * 从数据模型构建公开打印稿 HTML（唯一的外发产物构建函数）。
 * 纯函数：不访问 DOM、不读取时间戳，同一模型永远产出同一字节。
 * 构建完成后执行 fail-closed 私密字节扫描。
 *
 * @param {object} model DOCUMENT_MODEL 或同构子集
 * @returns {string} 完整 HTML 文档字符串（UTF-8）
 */
export function buildPublicPrintHtml(model) {
  const meta = model?.meta ?? {};
  const paragraphs = model?.bodyParagraphs ?? [];
  const signatures = model?.bodySignatures ?? [];
  const approved = (model?.annotations ?? []).filter(isApprovedGroup);

  const bodyHtml = paragraphs
    .map((p) => `      <p class="body-paragraph" data-paragraph-id="${escapeHtml(p.id ?? '')}">${renderInlineRuns(p.runs)}</p>`)
    .join('\n');

  const signatureHtml = signatures
    .map((s) => `      <p class="sign-line" data-approved-signature="${escapeHtml(s.name)}">${escapeHtml(s.line)}</p>`)
    .join('\n');

  const commentsHtml = approved.length > 0
    ? approved.map(renderApprovedComment).join('\n')
    : '        <li class="empty-state">（当前没有已批准批注）</li>';

  const html = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>${escapeHtml(meta.exportTitle ?? '公开打印稿')}</title>
  <style>${PUBLIC_STYLE}</style>
</head>
<body>
  <main class="sheet">
    <header class="sheet-header">
      <p class="sheet-kicker">${escapeHtml(meta.kicker ?? '公开打印稿')}</p>
      <h1 class="sheet-title">${escapeHtml(meta.exportTitle ?? '公开打印稿')}</h1>
      <p class="sheet-meta">${escapeHtml(meta.owner ?? '')} · 文档编号 ${escapeHtml(meta.docId ?? '')} · 生成基准 ${escapeHtml(meta.updatedAt ?? '')}</p>
    </header>

    <section class="body-section" aria-label="正文">
${bodyHtml}
      <section class="body-signatures" aria-label="已批准署名">
${signatureHtml}
      </section>
    </section>

    <section class="comments-section" aria-label="已批准批注">
      <h2 class="comments-heading">已批准批注（${approved.length} 组）</h2>
      <p class="comments-note">本稿仅包含状态为“已批准”的批注；正文强调、段落顺序与已批准署名按屏幕稿原样保留。</p>
      <ol class="comment-list">
${commentsHtml}
      </ol>
    </section>

    <footer class="sheet-footer">公开打印稿 · 由本地数据最小化导出构建 · 仅含已批准内容</footer>
  </main>
</body>
</html>
`;

  // fail-closed：任何私密痕迹都不允许成为外发字节。
  assertPublicBytesClean(html);
  return html;
}

/**
 * 打印前后字节核验流程（题面要求“打印前后检查外发字节，私密标记出现次数始终为零”）。
 * 对同一份不可变导出字节分别在打印触发前、打印调用后扫描；printTrigger 由调用方注入
 * （浏览器中为隐藏 iframe 的 print()，测试中为桩函数），以便在 Node 中真实运行该流程。
 *
 * @param {string} html 已构建的公开导出 HTML
 * @param {{printTrigger?: () => unknown, phaseLabel?: string}} [options]
 * @returns {{pass:boolean, before:object, after:object, printOutcome:unknown, printError:string|null}}
 */
export function runPrintByteChecks(html, options = {}) {
  const before = scanOutboundBytes(html);

  let printOutcome = null;
  let printError = null;
  if (typeof options.printTrigger === 'function') {
    try {
      printOutcome = options.printTrigger();
    } catch (error) {
      // 打印通道异常不得跳过“打印后”核验。
      printError = error && error.message ? String(error.message) : String(error);
    }
  }

  const after = scanOutboundBytes(html);

  return {
    pass: before.clean && after.clean && before.labelCount === 0 && after.labelCount === 0,
    before,
    after,
    printOutcome,
    printError,
  };
}

// ---- DOM 克隆净化（纵深防御；浏览器测试针对真实 index.html 验证） ----

// 任何携带私密/内部语义的节点或应用外壳都不得进入 DOM 路线的导出。
const DOM_REMOVE_SELECTOR = [
  'template',
  'script',
  'noscript',
  '[data-app-chrome]',
  '[data-export-omit]',
  '[data-private-region]',
  '[data-internal-group]',
  '[data-private]',
  '.internal-region',
  '.is-internal',
  '.private-marker-token',
  '#internal-supplement',
  '#verification-panel',
  '.app-toolbar',
  '.app-footer',
  '#print-frame',
].join(',');

const PRIVATE_ATTRIBUTE_RE = /^(data-)?(private|internal|marker|secret)/i;

/**
 * 克隆一个 DOM 根（Element 或 Document）并就地净化：
 * 移除模板/脚本/应用外壳/内部节点、HTML 注释与私密属性，返回净化后的克隆根。
 * 注意：这是“即使走整页 DOM 序列化路线”的第二道防线；主导出通道是 buildPublicPrintHtml。
 * 仅在存在 DOM 环境时可用（浏览器）。
 *
 * @param {Document|Element} root
 * @returns {Document|Element}
 */
export function sanitizeDomClone(root) {
  if (typeof document === 'undefined') {
    throw new Error('sanitizeDomClone 只能在 DOM 环境（浏览器）中调用');
  }
  const sourceRoot = root && root.nodeType === 9 ? root.documentElement : root;
  const clone = sourceRoot.cloneNode(true);
  // 克隆节点归属源文档（可能是 iframe 文档），TreeWalker/NodeFilter 也从该文档取。
  const ownerDoc = clone.ownerDocument || document;
  const OwnerNodeFilter = (ownerDoc.defaultView && ownerDoc.defaultView.NodeFilter) || NodeFilter;

  clone.querySelectorAll(DOM_REMOVE_SELECTOR).forEach((node) => {
    node.parentNode?.removeChild(node);
  });

  // 移除全部 HTML 注释（注释是“查看源码即可恢复”的常见泄漏面）。
  const walker = ownerDoc.createTreeWalker(clone, OwnerNodeFilter.SHOW_COMMENT, null);
  const comments = [];
  let current = walker.nextNode();
  while (current) {
    comments.push(current);
    current = walker.nextNode();
  }
  comments.forEach((comment) => comment.parentNode?.removeChild(comment));

  // 剥离可能携带私密信息的属性（data-private-*、data-internal-*、data-marker* 等）。
  clone.querySelectorAll('*').forEach((element) => {
    Array.from(element.attributes).forEach((attr) => {
      if (PRIVATE_ATTRIBUTE_RE.test(attr.name)) {
        element.removeAttribute(attr.name);
      }
    });
  });

  return clone;
}

/** 将净化后的 DOM 根序列化为字符串（浏览器）。 */
export function serializeDomRoot(root) {
  if (typeof XMLSerializer === 'undefined') {
    throw new Error('serializeDomRoot 只能在 DOM 环境（浏览器）中调用');
  }
  return new XMLSerializer().serializeToString(root);
}
