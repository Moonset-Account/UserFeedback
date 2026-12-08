/**
 * 公开副本导出（纯函数，无 DOM / 无文件系统依赖）。
 *
 * 数据最小化规则（题面验收的核心矛盾点）：
 *  - 导出的 32 个组件记录“都能找回草稿标记”：保留 draftMarker / draftReference，
 *    并在 exportHtmlWithDraftMarker 末尾以 HTML 注释形式写入标记（注释不会被屏幕渲染）；
 *  - 但“未分发的内部草稿必须在公开副本中消失”：记录中不包含 draft.text / secret /
 *    privateSentence，任何导出 JSON 文本都不得包含草稿正文；
 *  - 屏幕预览使用 slot-engine 的 renderCardHtml（不含标记注释），
 *    因此屏幕上只有已分发内容与合法后备文案。
 */

import { renderCardHtml, resolveCard, normalizeLayout } from './slot-engine.js';

export const EXPORT_FORMAT = 'feishu-share-component-export';
export const EXPORT_SCHEMA_VERSION = '1.0.0';

/**
 * 构造单个组件的公开导出记录。
 * @param {object} component 数据集中的组件
 * @param {string|string[]} [layout]
 * @returns {object}
 */
export function buildExportRecord(component, layout = 'template') {
  const order = normalizeLayout(layout);
  const resolved = resolveCard(component, order);
  const titleSlot = resolved.slots.find((slot) => slot.name === 'title');
  const defaultSlot = resolved.slots.find((slot) => slot.name === 'default');

  const publicRenderedHtml = renderCardHtml(component, order);
  const draft = component.internalDraft || {};
  const marker = draft.marker || null;
  const reference = draft.ref || null;

  // 仅用于导出归档的带标记 HTML：标记以注释形式存在，不含任何草稿正文。
  const exportHtmlWithDraftMarker = marker
    ? `${publicRenderedHtml}\n<!-- draft-marker:${marker} | draft-ref:${reference} | redacted:internal-draft-content -->\n`
    : `${publicRenderedHtml}\n`;

  return {
    format: EXPORT_FORMAT,
    schemaVersion: EXPORT_SCHEMA_VERSION,
    id: component.id,
    ordinal: component.ordinal,
    category: component.category,
    slotOrder: order,
    layout: order.join(' > '),
    title: {
      source: titleSlot.source, // 'distributed' | 'fallback'
      effectiveText: titleSlot.text,
      distributedText: component.distributed?.title ?? null,
      fallbackText: component.fallback?.title ?? null,
    },
    defaultSlot: {
      source: defaultSlot.source,
      effectiveBlocks: defaultSlot.blocks.map((block) => ({ kind: block.kind, text: block.text })),
    },
    publicRenderedHtml,
    exportHtmlWithDraftMarker,
    /** 草稿追踪标记（保留）——导出的 32 个组件均可据此找回标记。 */
    draftMarker: marker,
    draftReference: reference,
    dataMinimization: {
      draftContentIncluded: false,
      draftSecretIncluded: false,
      markerRetained: Boolean(marker),
      note: 'Internal draft prose is redacted; only the non-content marker/reference is retained.',
    },
  };
}

/**
 * 构造 32 个组件的导出 bundle（确定性输出：键序固定，无时间戳）。
 * @returns {object}
 */
export function buildExportBundle(components, layout = 'template') {
  const order = normalizeLayout(layout);
  const componentRecords = components.map((component) => buildExportRecord(component, order));
  return {
    format: `${EXPORT_FORMAT}-bundle`,
    schemaVersion: EXPORT_SCHEMA_VERSION,
    layout: order.join(' > '),
    count: componentRecords.length,
    components: componentRecords,
    draftMarkers: componentRecords.map((record) => record.draftMarker),
  };
}

/** 把 bundle 序列化为确定性 JSON 文本。 */
export function serializeBundle(bundle) {
  return `${JSON.stringify(bundle, null, 2)}\n`;
}

/** 从 bundle 中提取 marker -> componentId 映射。 */
export function markerIndex(bundle) {
  const index = new Map();
  for (const record of bundle.components) {
    index.set(record.draftMarker, record.id);
  }
  return index;
}
