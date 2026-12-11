// 审阅稿数据模型与“公开化”清洗。
//
// 内部稿是一棵节点树，节点类型：
//   - text:     { type:'text', value }
//   - strong:   合法强调，整个节点（含文字 "ins"/"del" 等字面词）必须保留
//   - ins:      插入标记 { type:'ins', children }
//   - del:      删除标记 { type:'del', children }，删除区内部可以再嵌套插入
//
// 对外只允许出现：text 节点、strong 节点、block 节点。任何带 ins/del
// 标记的内部结构都不能进入公开通道。

export function textNode(value) {
  return { type: 'text', value: String(value) };
}

export function block(children, id = null) {
  return { type: 'block', id, children };
}

export function ins(children, id = null) {
  return { type: 'ins', id, children };
}

export function del(children, id = null) {
  return { type: 'del', id, children };
}

export function strong(children, id = null) {
  return { type: 'strong', id, children };
}

function isContainer(node) {
  return node && typeof node === 'object' && Array.isArray(node.children);
}

/**
 * 把内部审阅稿清洗为“获准公开正文”。
 *
 * 规则（只依据结构，不使用正则猜标记）：
 *   1. text / strong / block 原样保留（strong 里即使出现 "ins"、"del"
 *      这样的同名字面词也属于作者正文，必须保留）；
 *   2. ins：修订获准，提升其子节点，标记本身丢弃；
 *   3. del：整段删除，连同其内部嵌套的 ins 一起丢弃，不产生任何字节；
 *   4. 未识别类型一律拒绝（白名单式防御）。
 */
export function sanitizeForPublic(node) {
  if (node == null) return null;

  if (node.type === 'text') {
    return { type: 'text', value: String(node.value) };
  }

  if (node.type === 'strong' || node.type === 'block') {
    const out = { type: node.type, children: [] };
    if (node.id != null) out.id = node.id;
    for (const child of node.children) {
      const kept = sanitizeForPublic(child);
      if (kept == null) continue;
      if (Array.isArray(kept)) out.children.push(...kept);
      else out.children.push(kept);
    }
    return out;
  }

  if (node.type === 'ins') {
    // 获准插入：提升子节点，标记不外发。
    const lifted = [];
    for (const child of node.children) {
      const kept = sanitizeForPublic(child);
      if (kept == null) continue;
      if (Array.isArray(kept)) lifted.push(...kept);
      else lifted.push(kept);
    }
    return lifted;
  }

  if (node.type === 'del') {
    // 删除区整体不可公开；嵌套 ins 同样丢弃。
    return null;
  }

  throw new Error(`sanitizeForPublic: 拒绝未登记的节点类型 ${JSON.stringify(node && node.type)}`);
}

/** 收集一棵（内部或公开）树的全部可见文字。 */
export function collectText(node, out = []) {
  if (node == null) return out;
  if (node.type === 'text') {
    out.push(node.value);
    return out;
  }
  if (isContainer(node)) {
    for (const child of node.children) collectText(child, out);
  }
  return out;
}

export function publicText(root) {
  return collectText(sanitizeForPublic(root)).join('');
}

function escapeHtml(value) {
  return String(value)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

/** 把清洗后的公开树渲染为安全 HTML（文本一律转义）。 */
export function renderPublicHtml(root) {
  const clean = sanitizeForPublic(root);
  if (clean == null) return '';
  return renderCleanNode(clean);
}

function renderCleanNode(node) {
  if (node.type === 'text') return escapeHtml(node.value);
  if (node.type === 'strong') {
    return `<strong>${node.children.map(renderCleanNode).join('')}</strong>`;
  }
  if (node.type === 'block') {
    return `<p${node.id != null ? ` data-block="${escapeHtml(node.id)}"` : ''}>${node.children
      .map(renderCleanNode)
      .join('')}</p>`;
  }
  throw new Error(`renderPublicHtml: 公开树中出现非法节点 ${JSON.stringify(node.type)}`);
}

/**
 * 下载副本内容。下载通道与在线通道使用同一份清洗结果，
 * 保证退稿/未确认内容无法借下载副本泄露。
 */
export function buildDownload(root) {
  const clean = sanitizeForPublic(root);
  return {
    mime: 'text/plain',
    text: clean == null ? '' : collectText(clean).join(''),
  };
}

/** 公开消息信封白名单：内部字段（状态、草稿、修订原因等）一律不带出。 */
export function toPublicEnvelope({ roundId, seq, revisionId, root, issuedAt }) {
  return {
    channel: 'feedback-studio/public-body/v1',
    roundId: String(roundId),
    seq: Number(seq),
    revisionId: String(revisionId),
    issuedAt: Number(issuedAt),
    bodyHtml: renderPublicHtml(root),
    bodyText: publicText(root),
    download: buildDownload(root),
  };
}
