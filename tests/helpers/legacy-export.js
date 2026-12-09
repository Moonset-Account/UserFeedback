/**
 * legacy-export.js — 题面所描述的“有缺陷的旧导出”测试夹具。
 *
 * 它故意直接序列化整个内部组件模型（包含 draft / internalNote），
 * 用来证明：(1) 合成数据中确实存在 32 份未分发草稿；
 * (2) 旧做法会让每份草稿在导出文本中被找回（即测试的泄漏断言是有效的，
 * 不是“永远通过”的空测试）。产品代码 src/ 中不存在任何这种导出路径。
 */

export function legacyExportJSON(cards) {
  return JSON.stringify(cards, null, 2);
}

export function legacyExportText(cards) {
  // 旧版“文本导出”同样把内部字段原样拼出。
  return cards
    .map((card) => [
      `[${card.id}]`,
      `title=${card.title ?? ''}`,
      `named=${card.namedSlot?.content ?? ''}`,
      `default=${card.defaultSlot?.content ?? ''}`,
      `draft=${card.draft ?? ''}`,
      `internalNote=${card.internalNote ?? ''}`,
    ].join('\n'))
    .join('\n---\n');
}
