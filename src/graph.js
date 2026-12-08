// src/graph.js
// 纯逻辑模块：脚注引用图的可达性分析、导出裁剪、摘要与 UTF-8 计量。
// 不依赖 DOM，可同时在浏览器（<script type="module">）与 Node 中运行。

export const SUMMARY_LIMIT_BYTES = 2048;

// 合成样例统一使用 fn-<数字> 形式的锚点标识。
const ID_PATTERN = /^fn-[0-9]+$/;

// 用 TextEncoder 统计真实 UTF-8 字节数（多字节字符按 2~4 字节计）。
const textEncoder = (typeof TextEncoder !== 'undefined')
  ? new TextEncoder()
  : { encode: (s) => Buffer.from(String(s), 'utf8') };

export function utf8ByteLength(text) {
  return textEncoder.encode(String(text)).length;
}

function safeId(id) {
  return typeof id === 'string' && ID_PATTERN.test(id);
}

function asArray(value) {
  return Array.isArray(value) ? value : [];
}

// 规整正文片段：{ type: 'text' | 'ref', text?, footnoteId? }
function normalizeSegments(paragraph, warnings) {
  const out = [];
  for (const seg of asArray(paragraph.segments)) {
    if (!seg || typeof seg !== 'object') continue;
    if (seg.type === 'ref') {
      if (safeId(seg.footnoteId)) {
        out.push({ type: 'ref', footnoteId: seg.footnoteId });
      } else {
        warnings.push(`段落 ${paragraph.id ?? '?'} 中存在非法引用标识，已忽略: ${String(seg.footnoteId)}`);
      }
    } else if (seg.type === 'text' && typeof seg.text === 'string') {
      out.push({ type: 'text', text: seg.text });
    }
  }
  return out;
}

/**
 * analyzeDocument(doc)
 * 输入合成文档对象，输出：
 *  - roots: 正文里出现的根引用（去重保序）
 *  - reachablePublic: 从根沿公开脚注引用边可达的脚注（去重保序，获准链）
 *  - excluded: 不可达脚注（含未公开脚注与公开孤儿脚注，导出必须剔除）
 *  - blockedPrivate: 获准链上出现的未公开脚注（防御性数据最小化告警）
 *  - missingTargets: 悬空引用目标
 *  - warnings / paragraphs / footnoteMap
 */
export function analyzeDocument(doc) {
  const input = doc && typeof doc === 'object' ? doc : {};
  const warnings = [];
  const footnoteMap = new Map();
  const paragraphs = [];

  for (const raw of asArray(input.footnotes)) {
    if (!raw || typeof raw !== 'object') continue;
    if (!safeId(raw.id)) {
      warnings.push(`存在非法脚注标识，已跳过: ${String(raw && raw.id)}`);
      continue;
    }
    if (footnoteMap.has(raw.id)) {
      warnings.push(`脚注标识重复，保留首次出现: ${raw.id}`);
      continue;
    }
    const refs = asArray(raw.refs).filter((ref) => {
      if (safeId(ref)) return true;
      warnings.push(`脚注 ${raw.id} 存在非法引用标识，已忽略: ${String(ref)}`);
      return false;
    });
    footnoteMap.set(raw.id, {
      id: raw.id,
      body: typeof raw.body === 'string' ? raw.body : '',
      refs,
      visibility: raw.visibility === 'private' ? 'private' : 'public',
      chapter: typeof raw.chapter === 'string' ? raw.chapter : '',
    });
  }

  for (const raw of asArray(input.paragraphs)) {
    if (!raw || typeof raw !== 'object') continue;
    const id = typeof raw.id === 'string' ? raw.id : `p-${paragraphs.length + 1}`;
    const segments = normalizeSegments(raw, warnings);
    paragraphs.push({ id, segments });
  }

  // 正文根引用：去重保序。
  const roots = [];
  const rootSet = new Set();
  for (const para of paragraphs) {
    for (const seg of para.segments) {
      if (seg.type === 'ref' && !rootSet.has(seg.footnoteId)) {
        rootSet.add(seg.footnoteId);
        roots.push(seg.footnoteId);
      }
    }
  }

  // 迭代式 BFS：显式 visited 集合保证环（互相指回、自环）下可终止，
  // 且每条获准脚注只保留一次；不会出现递归栈溢出。
  const reachablePublic = [];
  const visited = new Set();
  const blockedPrivate = new Set();
  const missingTargets = new Set();
  const queue = [];

  for (const root of roots) {
    if (!visited.has(root)) {
      visited.add(root);
      queue.push(root);
    }
  }

  while (queue.length > 0) {
    const id = queue.shift();
    const node = footnoteMap.get(id);
    if (!node) {
      missingTargets.add(id);
      continue;
    }
    if (node.visibility === 'private') {
      // 获准链触到未公开脚注：不进入公开导出、不继续沿它外扩。
      blockedPrivate.add(id);
      continue;
    }
    reachablePublic.push(id);
    for (const ref of node.refs) {
      if (!visited.has(ref)) {
        visited.add(ref);
        queue.push(ref);
      }
    }
  }

  const excluded = [];
  for (const id of footnoteMap.keys()) {
    if (!reachablePublic.includes(id)) excluded.push(id);
  }

  return {
    roots,
    reachablePublic,
    excluded,
    blockedPrivate: [...blockedPrivate],
    missingTargets: [...missingTargets],
    warnings,
    paragraphs,
    footnoteMap,
  };
}

// 记录每条脚注在正文里被引用的全部位置（供“指回正文”锚点使用）。
export function buildCitationIndex(paragraphs) {
  const index = new Map();
  for (const para of paragraphs) {
    let nth = 0;
    for (const seg of para.segments) {
      if (seg.type !== 'ref') continue;
      nth += 1;
      if (!index.has(seg.footnoteId)) index.set(seg.footnoteId, []);
      index.get(seg.footnoteId).push({ paragraphId: para.id, nth });
    }
  }
  return index;
}

/**
 * buildPublicExport(doc)
 * 按可达性裁剪公开文档：只保留获准链上的公开脚注，其余一律剔除。
 */
export function buildPublicExport(doc) {
  const analysis = analyzeDocument(doc);
  const keep = new Set(analysis.reachablePublic);
  const citationIndex = buildCitationIndex(analysis.paragraphs);

  const paragraphs = analysis.paragraphs.map((para) => ({
    id: para.id,
    segments: para.segments
      .filter((seg) => seg.type === 'text' || keep.has(seg.footnoteId))
      .map((seg) => (seg.type === 'ref' ? { type: 'ref', footnoteId: seg.footnoteId } : { ...seg })),
  }));

  const footnotes = analysis.reachablePublic.map((id) => {
    const node = analysis.footnoteMap.get(id);
    return {
      id: node.id,
      body: node.body,
      refs: node.refs.filter((ref) => keep.has(ref)),
      citations: citationIndex.get(id) || [],
    };
  });

  return {
    paragraphs,
    footnotes,
    roots: analysis.roots.filter((id) => keep.has(id)),
    excluded: analysis.excluded,
    blockedPrivate: analysis.blockedPrivate,
    missingTargets: analysis.missingTargets,
    warnings: analysis.warnings,
  };
}

/**
 * buildPublicSummary(exportDoc, analysis)
 * 数据最小化摘要：不含任何脚注正文，只给计数与获准链标识。
 */
export function buildPublicSummary(exportDoc, analysis) {
  const privateTotal = [...analysis.footnoteMap.values()]
    .filter((node) => node.visibility === 'private').length;
  const lines = [
    '公开导出摘要 / Public export summary',
    `正文段落: ${exportDoc.paragraphs.length}`,
    `正文根引用: ${exportDoc.roots.length} -> ${exportDoc.roots.join(', ')}`,
    `获准链脚注(各保留一次): ${exportDoc.footnotes.length}`,
    `获准链: ${exportDoc.footnotes.map((f) => f.id).join(' -> ')}`,
    `不可达脚注已剔除: ${exportDoc.excluded.length} 条（其中未公开 ${privateTotal - analysis.blockedPrivate.length} 条、公开孤儿 ${exportDoc.excluded.length - privateTotal + analysis.blockedPrivate.length} 条）`,
    `获准链触达的未公开脚注(已拦截并告警): ${analysis.blockedPrivate.length} 条`,
    `悬空引用: ${exportDoc.missingTargets.length}`,
    `摘要 UTF-8 上限: ${SUMMARY_LIMIT_BYTES} 字节`,
  ];
  const summary = lines.join('\n');
  return {
    summary,
    bytes: utf8ByteLength(summary),
    limit: SUMMARY_LIMIT_BYTES,
    withinLimit: utf8ByteLength(summary) < SUMMARY_LIMIT_BYTES,
  };
}
