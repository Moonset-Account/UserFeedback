// src/naive.js
// 朴素“全量 JSON”导出器：模拟题面中未做字典化/去重/最小化的旧下载包。
// 它把每张卡的原因对象重复内嵌，并携带 stack / hostNote 等内部字段。
// 仅用于本地对照测量与测试（scripts/verify.mjs、test/），
// 浏览器应用的真实导出路径永远走 export-core.js 的最小化流水线。

function pad3(n) {
  return String(n).padStart(3, '0');
}

/**
 * 生成朴素 verbose JSON 文本（默认 2 空格缩进）。
 * 该产物故意包含内部字段与重复原因，用来量化“22881 字节基线”的张力。
 */
export function naiveExport(graph, { indent = 2 } = {}) {
  const causeById = new Map((graph.causes ?? []).map((c) => [c.id, c]));
  const payload = {
    package: 'feedback-diagnostic-download',
    format: 'diagnostic-export/0.9-verbose',
    charset: 'utf-8',
    exportedBy: 'browser-parallel-pipeline',
    datasetKey: graph.key,
    cards: (graph.entries ?? []).map((entry) => ({
      cardId: `card-${pad3(entry.id)}`,
      order: entry.id,
      title: entry.title,
      severity: entry.level,
      metricMs: entry.metric,
      conclusion: entry.summary,
      causes: entry.causes.map((causeId) => {
        const cause = causeById.get(causeId);
        return {
          causeId: `cause-${pad3(causeId)}`,
          causeName: cause ? cause.name : `unknown-${causeId}`,
          category: cause ? cause.tag : 'unknown',
          description: cause ? cause.detail : '',
        };
      }),
      backReferences: entry.back.map((backId) => `card-${pad3(backId)}`),
      internal: {
        stackTrace: entry.stack ?? '',
        hostNote: entry.hostNote ?? '',
        host: entry.host ?? '',
        pid: entry.pid ?? null,
        marker: entry.internalMarker ?? '',
      },
    })),
  };
  return `${JSON.stringify(payload, null, indent)}\n`;
}
