/**
 * share-model.js — 分享组件的纯逻辑层（不依赖 DOM，可在浏览器与 Node 测试中复用）。
 *
 * 题面核心约束：
 *  1. 预览只呈现“分发到标题 / 具名插槽 / 无名插槽”的公开内容；
 *  2. 导出的“公开副本”只能包含公开投影字段，内部草稿 draft 绝不进入任何输出文本；
 *  3. 插槽内容按画面顺序（slotOrder）写入导出；
 *  4. 标题有分发值时用分发值；省略（null / 空串 / 纯空白）时用后备文案。
 */

export const SLOT_KINDS = Object.freeze({
  NAMED: 'named', // 具名插槽：#meta
  DEFAULT: 'default', // 无名插槽（默认插槽）
});

/** 两种插槽的规范显示顺序；交换顺序即反转该数组。 */
export const CANONICAL_SLOT_ORDERS = Object.freeze({
  NAMED_FIRST: Object.freeze([SLOT_KINDS.NAMED, SLOT_KINDS.DEFAULT]),
  DEFAULT_FIRST: Object.freeze([SLOT_KINDS.DEFAULT, SLOT_KINDS.NAMED]),
});

export const DEFAULT_FALLBACK_TITLE = '未命名分享 · 后备标题文案';

export const PUBLIC_EXPORT_KIND = 'share-component-public-copy';
export const PUBLIC_EXPORT_VERSION = 1;

/**
 * 规范化插槽顺序：只接受两种插槽各出现一次的排列，其余输入回退到“具名 → 无名”。
 * 这是防御性边界处理，保证导出顺序永远确定、可比较。
 */
export function normalizeSlotOrder(order) {
  if (!Array.isArray(order) || order.length !== 2) {
    return [...CANONICAL_SLOT_ORDERS.NAMED_FIRST];
  }
  const sorted = [...order].sort().join('|');
  if (sorted === [SLOT_KINDS.DEFAULT, SLOT_KINDS.NAMED].sort().join('|')) {
    return [order[0], order[1]];
  }
  return [...CANONICAL_SLOT_ORDERS.NAMED_FIRST];
}

export function swapSlotOrder(order) {
  const normalized = normalizeSlotOrder(order);
  return [normalized[1], normalized[0]];
}

/** 判断标题是否为“已分发”的有效文本（非 null、非空、非纯空白）。 */
export function hasDistributedTitle(title) {
  return typeof title === 'string' && title.trim().length > 0;
}

/**
 * 生成确定性合成卡片数据。
 * 每张卡片都持有一份从未分发到任何插槽/标题的内部草稿 draft（含唯一哨兵标记），
 * 用于回归扫描“旧导出把内部模型整体序列化导致草稿可被找回”的缺陷。
 * 全部输入均为随题合成的虚构内容，不包含任何真实用户数据。
 */
export function makeSyntheticCards(count = 32) {
  const total = Math.max(0, Number.isFinite(count) ? Math.floor(count) : 32);
  const cards = [];
  for (let i = 1; i <= total; i += 1) {
    const n = String(i).padStart(2, '0');
    const id = `share-card-${n}`;
    // 前两张之外的偶数卡片初始带分发标题；目标卡片 share-card-01 初始为“省略标题”。
    const initialTitle = i % 2 === 0 ? `分发标题 ${n}｜团队周报分享卡片` : null;
    cards.push({
      id,
      title: initialTitle,
      fallbackTitle: DEFAULT_FALLBACK_TITLE,
      namedSlot: {
        slotName: 'meta',
        label: '具名插槽 #meta',
        content: `具名插槽内容 ${n}：发布人 Feedback Studio（合成）· 编号 SYN-${n}。`,
      },
      defaultSlot: {
        label: '无名插槽（默认插槽）',
        content: `无名插槽内容 ${n}：这是已分发到默认插槽的公开正文，仅包含画面上可见的内容。`,
      },
      // —— 以下为内部私有数据，属于“未分发的草稿”，任何公开输出都不得包含 ——
      draft:
        `【内部草稿 DRAFT_SECRET_${n}】卡片 ${id} 的未公开草稿：` +
        `内部批注“${n} 号卡片措辞待定”，含待删字段 INTERNAL_NOTE_${n}。`,
      internalNote: `INTERNAL_NOTE_${n}`,
    });
  }
  return cards;
}

/** 收集一张卡片上所有绝不能出现在公开输出中的私有字符串（用于泄漏扫描）。 */
export function collectPrivateStrings(card) {
  const out = [];
  if (card && typeof card.draft === 'string' && card.draft.length > 0) out.push(card.draft);
  if (card && typeof card.internalNote === 'string' && card.internalNote.length > 0) {
    out.push(card.internalNote);
  }
  // 草稿中的唯一哨兵片段也单独作为扫描项，便于定位。
  const match = card && typeof card.draft === 'string' ? card.draft.match(/DRAFT_SECRET_\d+/) : null;
  if (match) out.push(match[0]);
  return [...new Set(out)];
}

/**
 * 白名单投影：把一张内部卡片模型转换为“公开副本”的卡片视图。
 *
 * 关键安全性质：
 *  - 只显式挑选 id / title / titleSource / slots 四个公开维度；
 *  - 绝不展开、复制或序列化 draft、internalNote 等内部字段；
 *  - slots 数组顺序严格等于画面顺序 slotOrder；
 *  - 标题省略时回退到后备文案，并以 titleSource 标明来源，便于核验。
 */
export function projectPublicCard(card, slotOrder = CANONICAL_SLOT_ORDERS.NAMED_FIRST) {
  const order = normalizeSlotOrder(slotOrder);
  const distributed = hasDistributedTitle(card?.title);
  const title = distributed ? card.title.trim() : (card?.fallbackTitle || DEFAULT_FALLBACK_TITLE);

  const slots = order.map((kind) => {
    if (kind === SLOT_KINDS.NAMED) {
      const named = card?.namedSlot ?? {};
      return {
        kind: SLOT_KINDS.NAMED,
        slot: `#${typeof named.slotName === 'string' && named.slotName ? named.slotName : 'named'}`,
        label: typeof named.label === 'string' && named.label ? named.label : '具名插槽',
        content: typeof named.content === 'string' ? named.content : '',
      };
    }
    const def = card?.defaultSlot ?? {};
    return {
      kind: SLOT_KINDS.DEFAULT,
      slot: 'default',
      label: typeof def.label === 'string' && def.label ? def.label : '无名插槽（默认插槽）',
      content: typeof def.content === 'string' ? def.content : '',
    };
  });

  // 注意：返回对象中刻意不存在任何 draft / internal 字段。
  return Object.freeze({
    id: String(card?.id ?? 'unknown-card'),
    title,
    titleSource: distributed ? 'distributed' : 'fallback',
    slots: Object.freeze(slots),
  });
}

/** 生成完整公开副本对象（结构化，供 JSON 导出与测试断言）。 */
export function buildPublicCopy(cards, slotOrder = CANONICAL_SLOT_ORDERS.NAMED_FIRST) {
  const order = normalizeSlotOrder(slotOrder);
  const list = Array.isArray(cards) ? cards : [];
  return Object.freeze({
    kind: PUBLIC_EXPORT_KIND,
    version: PUBLIC_EXPORT_VERSION,
    count: list.length,
    slotOrder: [...order],
    slotOrderLabels: order.map(slotKindLabel),
    cards: list.map((card) => projectPublicCard(card, order)),
  });
}

export function slotKindLabel(kind) {
  return kind === SLOT_KINDS.NAMED ? '具名插槽' : '无名插槽';
}

function escapeTextLine(value) {
  // 文本副本按行序列化；把换行压成可见转义，保证一张卡片的字段不会伪造新行。
  return String(value ?? '').replace(/\r\n?/g, '\\n').replace(/\n/g, '\\n');
}

/**
 * 生成人类可读的公开副本纯文本。顺序与画面一致：
 * 标题行之后，按 slotOrder 依次输出具名/无名插槽内容。
 */
export function renderPublicText(cards, slotOrder = CANONICAL_SLOT_ORDERS.NAMED_FIRST) {
  const copy = buildPublicCopy(cards, slotOrder);
  const orderLabel = copy.slotOrder.map(slotKindLabel).join(' → ');
  const lines = [];
  lines.push('分享组件 · 公开副本（Public Copy）');
  lines.push(`导出类型：${copy.kind} v${copy.version}`);
  lines.push(`组件数量：${copy.count}`);
  lines.push(`插槽画面顺序：${orderLabel}`);
  lines.push('说明：本副本仅包含已分发到标题与两个插槽的公开内容；未分发的内部字段已通过白名单投影剔除。');
  lines.push('='.repeat(64));

  copy.cards.forEach((pub, index) => {
    lines.push(`[${index + 1}/${copy.count}] ${pub.id}`);
    const titleTag = pub.titleSource === 'distributed' ? '分发标题' : '后备标题（标题省略）';
    lines.push(`标题（${titleTag}）：${escapeTextLine(pub.title)}`);
    for (const slot of pub.slots) {
      lines.push(`  〔${slot.label}｜${slot.slot}〕${escapeTextLine(slot.content)}`);
    }
    lines.push('-'.repeat(64));
  });

  if (copy.count === 0) {
    lines.push('（当前没有组件）');
  }
  return lines.join('\n');
}

/** 生成公开副本 JSON 文本（白名单投影后的结果）。 */
export function renderPublicJSON(cards, slotOrder = CANONICAL_SLOT_ORDERS.NAMED_FIRST) {
  return JSON.stringify(buildPublicCopy(cards, slotOrder), null, 2);
}

/**
 * 防御性泄漏扫描：检查任意输出文本中是否出现任一卡片的私有字符串。
 * 返回命中列表（只带卡片 id 与哨兵名，不把整段草稿回显到产品 UI）。
 */
export function findDraftLeaks(outputText, cards) {
  const text = typeof outputText === 'string' ? outputText : String(outputText ?? '');
  const leaks = [];
  for (const card of Array.isArray(cards) ? cards : []) {
    for (const secret of collectPrivateStrings(card)) {
      if (secret && text.includes(secret)) {
        const marker = secret.match(/DRAFT_SECRET_\d+|INTERNAL_NOTE_\d+/)?.[0] ?? 'private-field';
        leaks.push({ cardId: card.id, marker, secretLength: secret.length });
      }
    }
  }
  return leaks;
}

/**
 * 递归校验投影对象中不存在任何内部键名。供测试与核验页使用。
 */
export function findForbiddenKeys(value, forbidden = ['draft', 'internalNote', 'internal', 'privateDraft']) {
  const hits = [];
  const walk = (node, path) => {
    if (Array.isArray(node)) {
      node.forEach((item, i) => walk(item, `${path}[${i}]`));
      return;
    }
    if (node && typeof node === 'object') {
      for (const [key, val] of Object.entries(node)) {
        if (forbidden.includes(key)) hits.push(`${path}.${key}`);
        walk(val, path ? `${path}.${key}` : key);
      }
    }
  };
  walk(value, '$');
  return hits;
}
