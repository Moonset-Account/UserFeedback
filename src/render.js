// 浏览器侧渲染：内部审阅稿（带标记可视化）、公开正文（无标记）、本地下载。

import { buildDownload, renderPublicHtml, sanitizeForPublic } from './model.js';

function escapeHtml(value) {
  return String(value)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

/** 渲染内部稿：保留 ins/del 标记并可视化，仅用于编辑页，不进入公开通道。 */
export function renderInternalHtml(node) {
  if (node == null) return '';
  switch (node.type) {
    case 'text':
      return escapeHtml(node.value);
    case 'strong':
      return `<strong>${node.children.map(renderInternalHtml).join('')}</strong>`;
    case 'block':
      return `<p${node.id ? ` data-block="${escapeHtml(node.id)}"` : ''}>${node.children
        .map(renderInternalHtml)
        .join('')}</p>`;
    case 'ins':
      return `<ins class="track ins" data-track="ins">${node.children
        .map(renderInternalHtml)
        .join('')}</ins>`;
    case 'del':
      return `<del class="track del" data-track="del">${node.children
        .map(renderInternalHtml)
        .join('')}</del>`;
    default:
      throw new Error(`renderInternalHtml: 未登记节点类型 ${JSON.stringify(node.type)}`);
  }
}

/** 公开渲染走清洗管线，确保与消息通道、下载副本完全一致。 */
export function renderPublicView(root) {
  return renderPublicHtml(root);
}

/** 再次断言公开树里不存在任何内部标记（防御性自检）。 */
export function assertNoTrackMarks(root) {
  const clean = sanitizeForPublic(root);
  const stack = clean == null ? [] : [clean];
  while (stack.length) {
    const node = stack.pop();
    if (node && typeof node === 'object') {
      if (node.type === 'ins' || node.type === 'del') {
        throw new Error(`防御性自检失败：公开树仍含内部标记 ${node.type}`);
      }
      if (Array.isArray(node.children)) stack.push(...node.children);
    }
  }
}

export function downloadPublicCopy(root, filename = 'public-copy.txt') {
  const { mime, text } = buildDownload(root);
  const blob = new Blob([text], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  return text;
}
