// src/protocol.js
// FDC1 — Feedback Diagnostic Compact package, version 1.
//
// 这是“经过 Worker 导出、公开读者可独立读取”的 UTF-8 下载包格式：
// 行式文本、无外部依赖、可直接用任意文本编辑器打开。
//
// 文法（每条记录以 '\n' 结尾；所有文本字段不得包含 '\r'、'\n'、'|'）：
//   FDC1
//   D|<datasetKey>|<entryCount>|<causeCount>
//   C|<causeId>|<name>|<tag>|<detail>
//   E|<entryId>|<title>|<level>|<metric>|<causeIdsCsv>|<backIdsCsv>|<summary>
//   END
//
// 身份由显式稳定 id 承载：记录行的先后只表示展示顺序。
// 因此同名原因互换 C 行次序、或引用 CSV 内次序变化，都不会改变指代。

export const MAGIC = 'FDC1';
export const FORMAT_VERSION = 1;

// 题面验收线：32 个入口 × 4 个共用原因的整份 UTF-8 包 <= 6 KiB。
export const BUDGET_ROUND32_BYTES = 6 * 1024; // 6144

const SEP = '|';

export class FdcError extends Error {
  constructor(code, message) {
    super(message);
    this.name = 'FdcError';
    this.code = code;
  }
}

// 浏览器与 Node 16 均提供全局 TextEncoder，保证字节数按 UTF-8 计算。
export function utf8Bytes(text) {
  return new TextEncoder().encode(text).length;
}

function checkText(value, field) {
  if (typeof value !== 'string') {
    throw new FdcError('FDC_TYPE', `${field} 必须是字符串，实际为 ${typeof value}`);
  }
  if (/[\r\n|]/.test(value)) {
    throw new FdcError('FDC_FIELD', `${field} 含非法字符（换行或 |）`);
  }
  return value;
}

function toPositiveInt(value, field) {
  const n = Number(value);
  if (!Number.isInteger(n) || n <= 0) {
    throw new FdcError('FDC_ID', `${field} 必须是正整数 id，收到 ${String(value)}`);
  }
  return n;
}

function encodeIdCsv(list, field) {
  if (!Array.isArray(list)) {
    throw new FdcError('FDC_TYPE', `${field} 必须是 id 数组`);
  }
  return list.map((id, index) => toPositiveInt(id, `${field}[${index}]`)).join(',');
}

/**
 * 将公开诊断图编码为 FDC1 文本。
 * 输入形状见 dataset.js 的 PublicGraph。
 */
export function encodePackage(graph) {
  if (!graph || typeof graph !== 'object') {
    throw new FdcError('FDC_TYPE', 'graph 必须是对象');
  }
  const causes = Array.isArray(graph.causes) ? graph.causes : [];
  const entries = Array.isArray(graph.entries) ? graph.entries : [];

  const lines = [
    MAGIC,
    `D|${checkText(graph.key ?? 'dataset', 'graph.key')}|${entries.length}|${causes.length}`,
    '# FDC1 v1 grammar: C|id|name|tag|detail ; E|id|title|level|metric|causeIdsCsv|backIdsCsv|summary ; stable ids; row order is display order',
  ];

  const causeIds = new Set();
  for (const cause of causes) {
    const id = toPositiveInt(cause.id, 'cause.id');
    if (causeIds.has(id)) {
      throw new FdcError('FDC_DUP', `原因 id 重复：${id}`);
    }
    causeIds.add(id);
    lines.push([
      'C',
      id,
      checkText(cause.name, `cause#${id}.name`),
      checkText(cause.tag ?? '', `cause#${id}.tag`),
      checkText(cause.detail ?? '', `cause#${id}.detail`),
    ].join(SEP));
  }

  const entryIds = new Set();
  for (const entry of entries) {
    const id = toPositiveInt(entry.id, 'entry.id');
    if (entryIds.has(id)) {
      throw new FdcError('FDC_DUP', `入口 id 重复：${id}`);
    }
    entryIds.add(id);

    const level = checkText(entry.level ?? 'info', `entry#${id}.level`);
    if (!/^[a-z]{1,12}$/.test(level)) {
      throw new FdcError('FDC_FIELD', `entry#${id}.level 非法：${level}`);
    }
    const metric = Number(entry.metric ?? 0);
    if (!Number.isFinite(metric)) {
      throw new FdcError('FDC_METRIC', `entry#${id}.metric 不是有限数值`);
    }

    lines.push([
      'E',
      id,
      checkText(entry.title, `entry#${id}.title`),
      level,
      String(metric),
      encodeIdCsv(entry.causes ?? [], `entry#${id}.causes`),
      encodeIdCsv(entry.back ?? [], `entry#${id}.back`),
      checkText(entry.summary ?? '', `entry#${id}.summary`),
    ].join(SEP));
  }

  lines.push('END');
  return `${lines.join('\n')}\n`;
}

function parseIdCsv(raw, field) {
  if (raw === '') return [];
  return raw.split(',').map((token, index) => {
    if (!/^\d+$/.test(token)) {
      throw new FdcError('FDC_ID', `${field}[${index}] 不是正整数：${token}`);
    }
    return Number(token);
  });
}

/**
 * 解码 FDC1 文本并做引用完整性校验。
 * 任何结构错误都抛出 FdcError（code 以 FDC_ 开头），绝不静默返回残缺图。
 */
export function decodePackage(text) {
  if (typeof text !== 'string') {
    throw new FdcError('FDC_TYPE', '包文本必须是 UTF-8 字符串');
  }
  // 容忍 CRLF；编码端始终输出 LF。
  const lines = text.split(/\r?\n/);
  if (lines.length > 0 && lines[lines.length - 1] === '') lines.pop();

  if (lines.length < 2 || lines[0] !== MAGIC) {
    throw new FdcError('FDC_MAGIC', '不是 FDC1 包：首行必须是 FDC1');
  }

  const header = lines[1].split(SEP);
  if (header.length !== 4 || header[0] !== 'D') {
    throw new FdcError('FDC_HEADER', '第二行必须是 D|<key>|<entries>|<causes>');
  }
  const key = header[1];
  const declaredEntries = Number(header[2]);
  const declaredCauses = Number(header[3]);
  if (!Number.isInteger(declaredEntries) || !Number.isInteger(declaredCauses)
      || declaredEntries < 0 || declaredCauses < 0) {
    throw new FdcError('FDC_HEADER', 'D 头计数非法');
  }

  const causes = [];
  const entries = [];
  let index = 2;
  let ended = false;

  for (; index < lines.length; index += 1) {
    const line = lines[index];
    if (line === 'END') {
      ended = true;
      index += 1;
      break;
    }
    // 注释行（以 # 开头）仅供人类读者理解文法，解码时跳过。
    if (line.startsWith('#')) {
      continue;
    }
    if (line === '') {
      throw new FdcError('FDC_RECORD', `第 ${index + 1} 行为空`);
    }
    const parts = line.split(SEP);
    if (parts[0] === 'C') {
      if (parts.length !== 5) {
        throw new FdcError('FDC_RECORD', `第 ${index + 1} 行 C 记录应有 5 个字段，实际 ${parts.length}`);
      }
      causes.push({
        id: toPositiveInt(parts[1], `第 ${index + 1} 行 cause id`),
        name: parts[2],
        tag: parts[3],
        detail: parts[4],
      });
    } else if (parts[0] === 'E') {
      if (parts.length !== 8) {
        throw new FdcError('FDC_RECORD', `第 ${index + 1} 行 E 记录应有 8 个字段，实际 ${parts.length}`);
      }
      const level = parts[3];
      if (!/^[a-z]{1,12}$/.test(level)) {
        throw new FdcError('FDC_FIELD', `第 ${index + 1} 行 level 非法：${level}`);
      }
      const metric = Number(parts[4]);
      if (!Number.isFinite(metric)) {
        throw new FdcError('FDC_METRIC', `第 ${index + 1} 行 metric 非法`);
      }
      entries.push({
        id: toPositiveInt(parts[1], `第 ${index + 1} 行 entry id`),
        title: parts[2],
        level,
        metric,
        causes: parseIdCsv(parts[5], `第 ${index + 1} 行 causes`),
        back: parseIdCsv(parts[6], `第 ${index + 1} 行 back`),
        summary: parts[7],
      });
    } else {
      throw new FdcError('FDC_RECORD', `第 ${index + 1} 行记录类型未知：${parts[0]}`);
    }
  }

  if (!ended) {
    throw new FdcError('FDC_TAIL', '缺少 END 结束行');
  }
  if (index !== lines.length) {
    throw new FdcError('FDC_TAIL', 'END 之后存在多余内容');
  }
  if (causes.length !== declaredCauses || entries.length !== declaredEntries) {
    throw new FdcError(
      'FDC_COUNT',
      `计数不符：头部声明 ${declaredEntries} 入口/${declaredCauses} 原因，实际 ${entries.length}/${causes.length}`,
    );
  }

  const causeMap = new Map();
  for (const cause of causes) {
    if (causeMap.has(cause.id)) throw new FdcError('FDC_DUP', `原因 id 重复：${cause.id}`);
    causeMap.set(cause.id, cause);
  }
  const entryMap = new Map();
  for (const entry of entries) {
    if (entryMap.has(entry.id)) throw new FdcError('FDC_DUP', `入口 id 重复：${entry.id}`);
    entryMap.set(entry.id, entry);
  }

  // 引用完整性：所有因果/回指必须能读回真实记录。
  for (const entry of entries) {
    for (const causeId of entry.causes) {
      if (!causeMap.has(causeId)) {
        throw new FdcError('FDC_REFERENCE', `入口 #${entry.id} 引用了不存在的原因 #${causeId}`);
      }
    }
    for (const backId of entry.back) {
      if (!entryMap.has(backId)) {
        throw new FdcError('FDC_REFERENCE', `入口 #${entry.id} 回指了不存在的入口 #${backId}`);
      }
    }
  }

  return { format: MAGIC, key, causes, entries };
}

/** 计算图中的关系统计（供 UI 与测试共用）。 */
export function graphStats(graph) {
  const entries = graph.entries ?? [];
  const causes = graph.causes ?? [];
  const causeEdges = entries.reduce((sum, e) => sum + (e.causes?.length ?? 0), 0);
  const backEdges = entries.reduce((sum, e) => sum + (e.back?.length ?? 0), 0);
  return {
    entries: entries.length,
    causes: causes.length,
    causeEdges,
    backEdges,
    sharedCauseIds: causes.filter((c) => entries.filter((e) => e.causes.includes(c.id)).length >= 2).map((c) => c.id),
  };
}
