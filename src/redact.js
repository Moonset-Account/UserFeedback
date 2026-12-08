// src/redact.js
// 防御性数据最小化：进入 Worker / 下载包之前，只保留公开诊断字段。
// 内部堆栈文字（stack）与主机备注（hostNote / host / pid 等）在边界处剥离，
// 并且对最终包文本做一次“外泄扫描”，双重保险。

// 任何情况下都不得进入公开包的内部字段名（精确匹配）。
export const DENY_KEYS = new Set([
  'stack',
  'stackTrace',
  'stacktrace',
  'internalStack',
  'hostNote',
  'host_note',
  'host',
  'hostname',
  'machine',
  'pid',
  'processId',
  'env',
  'environment',
  'internal',
  'debug',
  'raw',
  'credentials',
  'token',
  'secret',
]);

/**
 * 把完整诊断图投影为公开图（全新对象，不共享内部字段引用）。
 * 公开形状与 protocol.encodePackage 的输入一致。
 */
export function toPublicGraph(graph) {
  if (!graph || typeof graph !== 'object') {
    throw new TypeError('toPublicGraph: graph 必须是对象');
  }
  return {
    key: graph.key ?? 'dataset',
    title: graph.title ?? '',
    causes: (graph.causes ?? []).map((cause) => ({
      id: cause.id,
      name: cause.name,
      tag: cause.tag ?? '',
      detail: cause.detail ?? '',
    })),
    entries: (graph.entries ?? []).map((entry) => ({
      id: entry.id,
      title: entry.title,
      level: entry.level ?? 'info',
      metric: entry.metric ?? 0,
      causes: [...(entry.causes ?? [])],
      back: [...(entry.back ?? [])],
      summary: entry.summary ?? '',
    })),
  };
}

/**
 * 递归检查一个待导出对象是否携带 DENY_KEYS 字段。
 * 返回命中的字段路径数组（空数组表示干净）。
 */
export function findDeniedKeys(value, path = '$', seen = new Set()) {
  const hits = [];
  if (value === null || typeof value !== 'object') return hits;
  if (seen.has(value)) return hits;
  seen.add(value);
  if (Array.isArray(value)) {
    value.forEach((item, index) => {
      hits.push(...findDeniedKeys(item, `${path}[${index}]`, seen));
    });
    return hits;
  }
  for (const [key, val] of Object.entries(value)) {
    if (DENY_KEYS.has(key)) {
      hits.push(`${path}.${key}`);
    }
    hits.push(...findDeniedKeys(val, `${path}.${key}`, seen));
  }
  return hits;
}

/**
 * 对最终包文本做外泄扫描：
 * 1) 原始内部字符串值（堆栈全文、主机备注全文、主机名）不得原样出现；
 * 2) 包中不得出现被禁字段名。
 * 返回命中列表 [{ kind, label, evidence }]。
 */
export function scanPackageText(text, fullGraph) {
  const hits = [];
  const haystack = String(text);

  const leakValue = (label, value) => {
    if (typeof value === 'string' && value.length > 0 && haystack.includes(value)) {
      hits.push({ kind: 'raw-value', label, evidence: value.slice(0, 48) });
    }
  };

  for (const entry of fullGraph?.entries ?? []) {
    leakValue(`entry#${entry.id}.stack`, entry.stack);
    leakValue(`entry#${entry.id}.hostNote`, entry.hostNote);
    leakValue(`entry#${entry.id}.host`, entry.host);
    // 堆栈/备注中使用的合成标记也必须消失。
    if (entry.internalMarker) leakValue(`entry#${entry.id}.internalMarker`, entry.internalMarker);
  }

  for (const key of DENY_KEYS) {
    // 以单词边界匹配键名，避免误伤（本协议正文也不会出现这些词）。
    const pattern = new RegExp(`(^|[^A-Za-z0-9_])${key}([^A-Za-z0-9_]|$)`);
    if (pattern.test(haystack)) {
      hits.push({ kind: 'denied-key', label: key, evidence: key });
    }
  }
  return hits;
}
