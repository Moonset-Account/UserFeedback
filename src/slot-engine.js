/**
 * 分享组件插槽引擎（纯函数，无 DOM 依赖）。
 *
 * 语义实现（对应题面）：
 *  1. 每个组件模板有两个插槽出口，按“出口声明顺序”渲染：
 *       - title   ：具名插槽（标题），未分发时使用模板的合法后备标题；
 *       - default ：无名插槽（正文），未分发时使用模板的合法后备正文。
 *  2. 已分发内容按插槽名映射到出口，取代后备文案；后备文案不会与分发内容同时出现。
 *  3. 渲染顺序只由当前布局（出口顺序）决定，与数据对象键序/分发先后无关；
 *     交换插槽顺序（template <-> swapped）后，内容与隐私保证不变。
 *  4. 所有文本在进入 HTML 前经过转义；引擎本身从不读取 internalDraft 的正文，
 *     只提供 findForbiddenDraftLeaks 供测试与页面自检做防御性扫描。
 */

export const SLOT_TITLE = 'title';
export const SLOT_DEFAULT = 'default';

/** 两种标准布局：模板原始顺序，以及交换后的顺序。 */
export const LAYOUT_ORDERS = Object.freeze({
  template: Object.freeze([SLOT_TITLE, SLOT_DEFAULT]),
  swapped: Object.freeze([SLOT_DEFAULT, SLOT_TITLE]),
});

export const LAYOUT_LABELS = Object.freeze({
  template: '具名标题在前 → 无名正文在后（模板顺序）',
  swapped: '无名正文在前 → 具名标题在后（已交换顺序）',
});

/**
 * 把布局入参规范化为插槽名数组。
 * @param {string|string[]|null|undefined} layout
 * @returns {string[]}
 */
export function normalizeLayout(layout) {
  if (Array.isArray(layout)) {
    const order = layout.filter((name) => name === SLOT_TITLE || name === SLOT_DEFAULT);
    // 若调用方只给了一个合法出口，补齐另一个，保证两个出口都在。
    if (order.includes(SLOT_TITLE) && !order.includes(SLOT_DEFAULT)) order.push(SLOT_DEFAULT);
    if (order.includes(SLOT_DEFAULT) && !order.includes(SLOT_TITLE)) order.unshift(SLOT_TITLE);
    return order.slice(0, 2);
  }
  if (typeof layout === 'string' && LAYOUT_ORDERS[layout]) {
    return LAYOUT_ORDERS[layout].slice();
  }
  return LAYOUT_ORDERS.template.slice();
}

/** 空白（null/undefined/纯空白字符串）视为“未分发”。 */
export function isBlank(value) {
  if (value === null || value === undefined) return true;
  if (typeof value === 'string') return value.trim() === '';
  return false;
}

/** HTML 文本转义（防御性输出编码；不做任何过滤绕过相关的东西）。 */
export function escapeHtml(value) {
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/** 解析标题插槽：已分发（非空白）→ distributed；否则 → 合法后备标题。 */
export function resolveTitle(component) {
  const distributed = component?.distributed?.title;
  if (!isBlank(distributed)) {
    return { name: SLOT_TITLE, kind: 'named', source: 'distributed', text: String(distributed) };
  }
  return {
    name: SLOT_TITLE,
    kind: 'named',
    source: 'fallback',
    text: String(component?.fallback?.title ?? '分享组件 · 后备标题'),
  };
}

/** 解析无名正文插槽：过滤空白块；全部为空时回退到模板后备正文。 */
export function resolveDefault(component) {
  const rawBlocks = Array.isArray(component?.distributed?.body) ? component.distributed.body : [];
  const blocks = rawBlocks
    .map((block) => ({ kind: 'paragraph', text: block?.text }))
    .filter((block) => !isBlank(block.text));
  if (blocks.length > 0) {
    return { name: SLOT_DEFAULT, kind: 'default', source: 'distributed', blocks };
  }
  const fallbackBlocks = Array.isArray(component?.fallback?.defaultBlocks)
    ? component.fallback.defaultBlocks
    : [{ kind: 'paragraph', text: '分享组件的合法后备正文。' }];
  return {
    name: SLOT_DEFAULT,
    kind: 'default',
    source: 'fallback',
    blocks: fallbackBlocks
      .map((block) => ({ kind: 'paragraph', text: block?.text }))
      .filter((block) => !isBlank(block.text)),
  };
}

/**
 * 按给定布局顺序解析整张卡片的插槽。
 * @returns {{id:string, ordinal:number, layout:string[], slots:Array<object>}}
 */
export function resolveCard(component, layout = 'template') {
  const order = normalizeLayout(layout);
  const resolvers = { [SLOT_TITLE]: resolveTitle, [SLOT_DEFAULT]: resolveDefault };
  const slots = order.map((name) => resolvers[name](component));
  return {
    id: component.id,
    ordinal: component.ordinal,
    layout: order,
    slots,
  };
}

function renderTitleSlot(slot) {
  const badge = slot.source === 'distributed' ? '已分发标题' : '合法后备标题';
  return [
    '  <header class="slot slot--title"',
    `    data-slot="${SLOT_TITLE}" data-slot-name="${SLOT_TITLE}" data-slot-kind="named"`,
    `    data-title-source="${slot.source}">`,
    '    <h3 class="slot__title">',
    `      ${escapeHtml(slot.text)}`,
    '    </h3>',
    `    <span class="slot__badge slot__badge--${slot.source}">${badge}</span>`,
    '  </header>',
  ].join('\n');
}

function renderDefaultSlot(slot) {
  const paragraphs = slot.blocks
    .map((block) => `      <p class="slot__paragraph">${escapeHtml(block.text)}</p>`)
    .join('\n');
  const badge = slot.source === 'distributed' ? '已分发正文（无名插槽）' : '合法后备正文（无名插槽）';
  return [
    '  <section class="slot slot--default"',
    `    data-slot="${SLOT_DEFAULT}" data-slot-name="${SLOT_DEFAULT}" data-slot-kind="default"`,
    `    data-body-source="${slot.source}">`,
    '    <div class="slot__body">',
    paragraphs,
    '    </div>',
    `    <span class="slot__badge slot__badge--${slot.source}">${badge}</span>`,
    '  </section>',
  ].join('\n');
}

/**
 * 渲染单张分享卡片为 HTML 字符串。
 * 注意：此输出只包含已分发内容与合法后备文案，绝不包含 internalDraft。
 */
export function renderCardHtml(component, layout = 'template') {
  const resolved = resolveCard(component, layout);
  const slotHtml = resolved.slots
    .map((slot) => (slot.name === SLOT_TITLE ? renderTitleSlot(slot) : renderDefaultSlot(slot)))
    .join('\n');
  const layoutAttr = resolved.layout.join('-');
  return [
    `<article class="share-card"`,
    `  data-share-card="${escapeHtml(component.id)}"`,
    `  data-component-index="${Number(component.ordinal) - 1}"`,
    `  data-layout="${escapeHtml(layoutAttr)}">`,
    slotHtml,
    `  <footer class="share-card__foot">`,
    `    <span class="share-card__id">${escapeHtml(component.id)}</span>`,
    `    <span class="share-card__order">插槽顺序：${resolved.layout.map(escapeHtml).join(' → ')}</span>`,
    '  </footer>',
    '</article>',
  ].join('\n');
}

/** 渲染整个预览网格。 */
export function renderGridHtml(components, layout = 'template') {
  const cards = components.map((component) => renderCardHtml(component, layout)).join('\n');
  return [
    '<div class="preview-grid" id="preview-grid" data-preview-grid>',
    cards,
    '</div>',
  ].join('\n');
}

/**
 * 从卡片 HTML 中按出现顺序提取 data-slot 名称序列（供无 DOM 环境的测试使用）。
 * @param {string} cardHtml
 * @returns {string[]}
 */
export function extractSlotSequence(cardHtml) {
  const sequence = [];
  const re = /data-slot="(title|default)"/g;
  let match;
  while ((match = re.exec(cardHtml)) !== null) sequence.push(match[1]);
  return sequence;
}

/** 解码本引擎 escapeHtml 产生的实体（单遍替换，模拟浏览器 textContent 的实体解码）。 */
export function decodeHtmlEntities(text) {
  const map = { amp: '&', lt: '<', gt: '>', quot: '"', '#39': "'" };
  return String(text).replace(/&(amp|lt|gt|quot|#39);/g, (_, entity) => map[entity] ?? `&${entity};`);
}

/** 提取某个插槽块的内部文本（去标签并解码实体，仅用于字符串级断言，等价于 textContent）。 */
export function extractSlotText(cardHtml, slotName) {
  const tag = slotName === SLOT_TITLE ? 'header' : 'section';
  const re = new RegExp(`<${tag}[^>]*data-slot="${slotName}"[\\s\\S]*?</${tag}>`, 'i');
  const block = cardHtml.match(re);
  if (!block) return '';
  return decodeHtmlEntities(
    block[0]
      .replace(/<[^>]+>/g, '')
      .replace(/\s+/g, ' '),
  ).trim();
}

/**
 * 草稿泄漏扫描：在任意输出文本中查找内部草稿的正文/密令/私有句。
 * includeMarkers 为 true 时（屏幕预览场景）连草稿标记与内部 ref 也视为不得出现。
 * @returns {Array<{id:string, kind:string, preview:string}>}
 */
export function findDraftLeaks(text, components, options = {}) {
  const includeMarkers = options.includeMarkers === true;
  const leaks = [];
  if (typeof text !== 'string') return leaks;
  for (const component of components) {
    const draft = component?.internalDraft;
    if (!draft) continue;
    const needles = [
      { kind: 'draftText', value: draft.text },
      { kind: 'draftSecret', value: draft.secret },
      { kind: 'privateSentence', value: draft.privateSentence },
    ];
    if (includeMarkers) {
      needles.push({ kind: 'draftMarker', value: draft.marker });
      needles.push({ kind: 'draftRef', value: draft.ref });
    }
    for (const needle of needles) {
      if (needle.value && text.includes(needle.value)) {
        leaks.push({ id: component.id, kind: needle.kind, preview: String(needle.value).slice(0, 28) });
      }
    }
  }
  return leaks;
}

/** 高精度计时（浏览器与 Node 均可）。 */
export function nowMs() {
  if (typeof globalThis !== 'undefined' && globalThis.performance && typeof globalThis.performance.now === 'function') {
    return globalThis.performance.now();
  }
  return Date.now();
}
