/**
 * share-renderer.js — 预览列表的稳定身份渲染器（浏览器 DOM 层）。
 *
 * 稳定性契约（题面硬性指标）：
 *  - 每张卡片的根节点 <article data-card-id> 只在首次出现时创建一次，之后放入
 *    Map<id, Element> 长期持有；任何标题切换都只更新该卡片内部的文本节点，
 *    绝不重建、替换或移除其它卡片的根节点；
 *  - 列表渲染不使用 innerHTML 整体重绘（那会让所有子节点被替换）；
 *  - 插槽顺序交换时，只在每张卡片的 slot-track 内移动两个已存在的插槽节点
 *    （appendChild 移动，不新建节点），卡片根节点及其它卡片完全不动；
 *  - 所有数据文本一律通过 textContent 写入，合成内容中的 HTML 片段不会被执行。
 */

import { SLOT_KINDS, hasDistributedTitle } from './share-model.js';

let rootUidCounter = 0;

function setTextIfChanged(element, value) {
  const next = String(value ?? '');
  if (element.textContent !== next) element.textContent = next;
}

function createSlotNode(kind, card) {
  const slot = document.createElement('section');
  slot.className = `slot slot-${kind}`;
  slot.dataset.slot = kind;

  const label = document.createElement('div');
  label.className = 'slot-label';
  label.dataset.role = 'slot-label';

  const body = document.createElement('p');
  body.className = 'slot-content';
  body.dataset.role = 'slot-content';

  if (kind === SLOT_KINDS.NAMED) {
    const named = card.namedSlot ?? {};
    label.textContent = `具名插槽 #${named.slotName ?? 'named'}`;
    body.textContent = named.content ?? '';
  } else {
    const def = card.defaultSlot ?? {};
    label.textContent = def.label ?? '无名插槽（默认插槽）';
    body.textContent = def.content ?? '';
  }

  slot.append(label, body);
  return slot;
}

/** 创建一张卡片的完整 DOM（仅在该 id 首次进入预览时调用一次）。 */
export function createCardElement(card, slotOrder) {
  const order = Array.isArray(slotOrder) && slotOrder.length === 2
    ? slotOrder
    : [SLOT_KINDS.NAMED, SLOT_KINDS.DEFAULT];

  const root = document.createElement('article');
  root.className = 'share-card';
  root.dataset.cardId = card.id;
  root.dataset.instanceUid = `card-root-${(rootUidCounter += 1)}`;
  root.dataset.titleState = hasDistributedTitle(card.title) ? 'distributed' : 'fallback';

  const head = document.createElement('header');
  head.className = 'card-head';

  const title = document.createElement('h3');
  title.className = 'card-title';
  title.dataset.role = 'title';
  title.textContent = hasDistributedTitle(card.title) ? card.title.trim() : (card.fallbackTitle ?? '');

  const badge = document.createElement('span');
  badge.className = 'title-badge';
  badge.dataset.role = 'title-badge';
  badge.textContent = hasDistributedTitle(card.title) ? '分发标题' : '后备文案';

  head.append(title, badge);

  const track = document.createElement('div');
  track.className = 'slot-track';
  track.dataset.role = 'slot-track';
  track.dataset.order = order.join('+');
  for (const kind of order) track.appendChild(createSlotNode(kind, card));

  const foot = document.createElement('footer');
  foot.className = 'card-foot';

  const idTag = document.createElement('span');
  idTag.className = 'card-id';
  idTag.textContent = card.id;

  const toggleBtn = document.createElement('button');
  toggleBtn.type = 'button';
  toggleBtn.className = 'toggle-title-btn';
  toggleBtn.dataset.action = 'toggle-title';
  toggleBtn.dataset.cardId = card.id;
  toggleBtn.setAttribute('aria-pressed', String(hasDistributedTitle(card.title)));
  toggleBtn.textContent = hasDistributedTitle(card.title) ? '移去标题' : '加上标题';

  foot.append(idTag, toggleBtn);
  root.append(head, track, foot);
  return root;
}

export class PreviewRenderer {
  /**
   * @param {HTMLElement} listEl 预览列表容器
   * @param {{onToggleTitle?: (cardId: string) => void}} [handlers]
   */
  constructor(listEl, handlers = {}) {
    if (!(listEl instanceof HTMLElement)) {
      throw new Error('PreviewRenderer requires an HTMLElement list container');
    }
    this.listEl = listEl;
    this.handlers = handlers;
    /** @type {Map<string, HTMLElement>} cardId -> 持久卡片根节点 */
    this.roots = new Map();
    this.slotOrder = [SLOT_KINDS.NAMED, SLOT_KINDS.DEFAULT];

    // 事件委托：所有卡片的“加上/移去标题”按钮共用一个监听器，
    // 新增卡片无需重复绑定，也不会因为重绘而丢失监听。
    this._onClick = (event) => {
      const btn = event.target.closest?.('button[data-action="toggle-title"]');
      if (!btn || !this.listEl.contains(btn)) return;
      const id = btn.dataset.cardId;
      if (id && typeof this.handlers.onToggleTitle === 'function') {
        this.handlers.onToggleTitle(id, btn);
      }
    };
    this.listEl.addEventListener('click', this._onClick);
  }

  /** 供核验脚本读取某张卡片当前的插槽 DOM 顺序。 */
  getSlotDomOrder(cardId) {
    const root = this.roots.get(cardId);
    const track = root?.querySelector('[data-role="slot-track"]');
    if (!track) return null;
    return [...track.children].map((node) => node.dataset.slot);
  }

  /** 返回 cardId -> 根节点身份的快照（供稳定性核验比对引用）。 */
  identitySnapshot(ids) {
    const list = ids ?? [...this.roots.keys()];
    return new Map(list.map((id) => [id, this.roots.get(id) ?? null]));
  }

  /** 定向更新一张已存在卡片的可变区域；无变化时不写 DOM。 */
  updateCard(card) {
    const root = this.roots.get(card.id);
    if (!root) return;

    const distributed = hasDistributedTitle(card.title);
    const titleText = distributed ? card.title.trim() : (card.fallbackTitle ?? '');

    const titleEl = root.querySelector('[data-role="title"]');
    const badgeEl = root.querySelector('[data-role="title-badge"]');
    const btn = root.querySelector('button[data-action="toggle-title"]');

    if (titleEl) setTextIfChanged(titleEl, titleText);
    if (badgeEl) setTextIfChanged(badgeEl, distributed ? '分发标题' : '后备文案');
    if (btn) {
      setTextIfChanged(btn, distributed ? '移去标题' : '加上标题');
      const pressed = String(distributed);
      if (btn.getAttribute('aria-pressed') !== pressed) btn.setAttribute('aria-pressed', pressed);
    }
    const state = distributed ? 'distributed' : 'fallback';
    if (root.dataset.titleState !== state) root.dataset.titleState = state;

    // 插槽文本同样按值定向刷新（本场景中插槽内容不变，setTextIfChanged 会跳过写入）。
    const namedBody = root.querySelector('.slot-named [data-role="slot-content"]');
    const defaultBody = root.querySelector('.slot-default [data-role="slot-content"]');
    if (namedBody) setTextIfChanged(namedBody, card.namedSlot?.content ?? '');
    if (defaultBody) setTextIfChanged(defaultBody, card.defaultSlot?.content ?? '');
  }

  /**
   * 按给定画面顺序排列每张卡片内“已存在”的两个插槽节点。
   * 只移动节点，不创建/销毁，卡片根节点引用不变。
   */
  setSlotOrder(order) {
    const normalized = Array.isArray(order) && order.length === 2 ? [...order] : this.slotOrder;
    this.slotOrder = normalized;
    for (const root of this.roots.values()) {
      const track = root.querySelector('[data-role="slot-track"]');
      if (!track) continue;
      const byKind = new Map(
        [...track.children].map((node) => [node.dataset.slot, node]),
      );
      for (const kind of normalized) {
        const node = byKind.get(kind);
        if (node) track.appendChild(node); // 对已在文档中的节点是“移动”，不触发重建
      }
      if (track.dataset.order !== normalized.join('+')) {
        track.dataset.order = normalized.join('+');
      }
    }
  }

  /**
   * 全量协调：保证每个 card 都有持久根节点并按 cards 顺序排列；
   * 对已存在卡片只做定向更新；移除已不存在的尾部卡片根节点。
   * 题面场景中 cards 顺序恒定，因此不会发生卡片根节点移动。
   */
  render(cards, slotOrder) {
    if (Array.isArray(slotOrder)) this.setSlotOrder(slotOrder);

    const wantedIds = new Set();
    for (const card of cards) {
      wantedIds.add(card.id);
      let root = this.roots.get(card.id);
      if (!root) {
        root = createCardElement(card, this.slotOrder);
        this.roots.set(card.id, root);
        this.listEl.appendChild(root); // 仅新增卡片时插入
      } else {
        this.updateCard(card);
      }
    }

    // 清理被裁剪掉的卡片（32→45 场景不触发；保留以保证通用正确性）。
    for (const [id, root] of [...this.roots.entries()]) {
      if (!wantedIds.has(id)) {
        root.remove();
        this.roots.delete(id);
      }
    }

    // 顺序对齐（稳定场景下 root 已在正确位置，此循环不产生任何移动）。
    cards.forEach((card, index) => {
      const root = this.roots.get(card.id);
      const reference = this.listEl.children[index] ?? null;
      if (root && root !== reference) {
        this.listEl.insertBefore(root, reference);
      }
    });
  }

  destroy() {
    this.listEl.removeEventListener('click', this._onClick);
    this.roots.clear();
  }
}
