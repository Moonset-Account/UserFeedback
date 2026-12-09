/**
 * 企业手册导出锚点修复引擎（纯函数、零依赖、浏览器与 Node 共用）。
 *
 * 处理的题面现象（全部使用随题合成数据）：
 *  1. 百分号编码的中文标识：单次/双次编码、大小写十六进制混用、正文 id 与书签 href 编码不一致；
 *  2. 重复标题：同一文档内多个同名标题，需要按目录层级路径（tocPath）定位“原业务目标”；
 *  3. 不同文档里的同名锚点：裸片段链接必须按目录所属文档组 / 导出文件别名限定作用域；
 *  4. 被裁章节：只保留链接文字，公开模型中 href=null，原始地址不进入公开产物。
 *
 * 引擎只做同一次导出内部的锚点解析与公开副本序列化，绝不发起任何网络请求。
 */

/** 容错地进行百分号解码：无法组成合法转义的片段原样保留，不抛异常。 */
export function decodePercentTolerant(input) {
  if (typeof input !== 'string') return '';
  // 先把所有 %XX 还原为字节（按 Latin-1 收集），再按 UTF-8 容错解码，
  // 这样双次编码（%25E6...）在多轮归一化后也能还原为中文。
  const bytes = [];
  for (let i = 0; i < input.length; i += 1) {
    const ch = input[i];
    if (ch === '%' && /^[0-9A-Fa-f]{2}$/.test(input.slice(i + 1, i + 3))) {
      bytes.push(parseInt(input.slice(i + 1, i + 3), 16));
      i += 2;
    } else {
      const code = input.charCodeAt(i);
      bytes.push(code <= 0xff ? code : 0x3f); // 非 Latin-1 字符在这一步不会出现在编码串里
    }
  }
  try {
    return new TextDecoder('utf-8', { fatal: false }).decode(Uint8Array.from(bytes));
  } catch {
    return input;
  }
}

/**
 * 锚点标识归一化键：
 * 多轮百分号解码（覆盖单/双次编码）→ NFKC → 去除全部空白 → 小写。
 * 用于“正文锚点 id”与“书签片段”的等价匹配。
 */
export function normalizeAnchorKey(raw) {
  if (raw === null || raw === undefined) return '';
  let s = String(raw);
  for (let round = 0; round < 4; round += 1) {
    if (!/%[0-9A-Fa-f]{2}/.test(s)) break;
    const decoded = decodePercentTolerant(s);
    if (decoded === s) break;
    s = decoded;
  }
  return s
    .normalize('NFKC')
    .replace(/[\s 　]+/g, '')
    .toLowerCase();
}

/** 目录路径 / 标题文本的归一化（保留词间空格语义，仅做 NFKC 与空白折叠）。 */
export function normalizePathSegment(raw) {
  if (raw === null || raw === undefined) return '';
  return String(raw)
    .normalize('NFKC')
    .replace(/[\s 　]+/g, ' ')
    .trim()
    .toLowerCase();
}

export function escapeHtml(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/** 安全解析 href：拆出文档引用部分与片段；畸形输入返回空字段而不抛错。 */
export function parseBookmarkHref(rawHref) {
  const href = typeof rawHref === 'string' ? rawHref : '';
  const hashAt = href.indexOf('#');
  const beforeHash = hashAt >= 0 ? href.slice(0, hashAt) : href;
  const fragmentRaw = hashAt >= 0 ? href.slice(hashAt + 1) : '';
  return { href, beforeHash, fragmentRaw };
}

/** 从地址的“# 之前”部分提取候选文件名（如 employee-handbook.html）。 */
export function extractHtmlFileName(beforeHash) {
  if (!beforeHash) return null;
  const matches = [...beforeHash.matchAll(/([A-Za-z0-9._~-]+\.html)(?:[?#]|$)/g)];
  return matches.length ? matches[matches.length - 1][1] : null;
}

/** 从地址中提取导出清单里登记的文档令牌（合成数据，例如 DOC-TOKEN-HR-9F3A2C）。 */
export function extractDocToken(beforeHash, docRefs = []) {
  for (const ref of docRefs) {
    if (ref.token && beforeHash.includes(ref.token)) return ref.token;
  }
  return null;
}

/** 建立同一次导出的锚点索引。 */
export function buildAnchorIndex(bundle) {
  const docById = new Map();
  const recordsByDoc = new Map();
  const recordByBlockId = new Map();

  for (const doc of bundle.documents ?? []) {
    const aliasFiles = new Set([doc.fileName].filter(Boolean));
    for (const alias of bundle.docAliases ?? []) {
      if (alias.docId === doc.docId && alias.file) aliasFiles.add(alias.file);
    }
    const tokens = new Set();
    for (const ref of bundle.docRefs ?? []) {
      if (ref.docId === doc.docId && ref.token) tokens.add(ref.token);
    }
    docById.set(doc.docId, { doc, aliasFiles, tokens });
    recordsByDoc.set(doc.docId, []);

    for (const block of doc.blocks ?? []) {
      if (block.type !== 'heading' && block.type !== 'doc-title') continue;
      if (block.anchor === undefined || block.anchor === null) continue;
      const record = {
        blockId: block.blockId,
        docId: doc.docId,
        text: block.text,
        level: block.level ?? (block.type === 'doc-title' ? 0 : 2),
        rawAnchor: block.anchor,
        key: normalizeAnchorKey(block.anchor),
        path: Array.isArray(block.path) && block.path.length ? block.path : [block.text],
        visibility: block.visibility ?? 'public',
      };
      recordsByDoc.get(doc.docId).push(record);
      recordByBlockId.set(block.blockId, record);
    }
  }

  return { docById, recordsByDoc, recordByBlockId };
}

/**
 * 用目录层级路径为同键候选打分。
 * 从路径末端（自身标题）向前比较连续匹配的段数；完全同路径得满分。
 */
export function scorePathMatch(tocPath, blockPath) {
  const a = (tocPath ?? []).map(normalizePathSegment);
  const b = (blockPath ?? []).map(normalizePathSegment);
  if (!a.length || !b.length) return 0;
  let score = 0;
  const maxLen = Math.min(a.length, b.length);
  for (let k = 0; k < maxLen; k += 1) {
    if (a[a.length - 1 - k] === b[b.length - 1 - k]) score += 2 - k * 0.25; // 越靠自身权重越高
    else break;
  }
  // 完整路径一致额外奖励
  if (a.length === b.length && a.every((seg, i) => seg === b[i])) score += 10;
  return Number(score.toFixed(2));
}

function resolveDocScope(entry, parsed, index, bundle) {
  const fileName = extractHtmlFileName(parsed.beforeHash);
  if (fileName) {
    for (const [docId, info] of index.docById) {
      if (info.aliasFiles.has(fileName)) return { docId, scopeBy: `file:${fileName}` };
    }
  }
  const token = extractDocToken(parsed.beforeHash, bundle.docRefs ?? []);
  if (token) {
    for (const ref of bundle.docRefs ?? []) {
      if (ref.token === token) return { docId: ref.docId, scopeBy: `token:${token}` };
    }
  }
  if (entry.groupDocId && index.docById.has(entry.groupDocId)) {
    return { docId: entry.groupDocId, scopeBy: 'toc-group' };
  }
  return { docId: null, scopeBy: 'none' };
}

/**
 * 解析单条目录项。返回结构化结果；任何无法确定的情况都显式给出状态与原因，
 * 绝不静默猜测到第一个同名锚点。
 */
export function resolveEntry(entry, bundle, index) {
  const base = { no: entry.no, text: entry.text };

  // 1) 被裁章节：导出清单明确标记，公开副本只保留文字。
  if (entry.cutSectionId) {
    const section = (bundle.removedSections ?? []).find((s) => s.id === entry.cutSectionId);
    return {
      ...base,
      status: 'cut',
      cutSectionId: entry.cutSectionId,
      cutReason: section?.reason ?? 'section-trimmed',
      href: null,
      target: null,
      diagnostics: section ? [`裁撤章节 ${section.id}：仅保留链接文字`] : ['裁撤标记缺少清单记录'],
    };
  }

  const parsed = parseBookmarkHref(entry.rawHref);
  const scope = resolveDocScope(entry, parsed, index, bundle);
  if (!scope.docId) {
    return { ...base, status: 'unresolved', href: null, target: null, diagnostics: ['无法从地址或目录组确定文档作用域'] };
  }

  const key = normalizeAnchorKey(parsed.fragmentRaw);
  const records = index.recordsByDoc.get(scope.docId) ?? [];

  // 无片段的文档级链接 → 指向该文档标题块。
  if (key === '') {
    const titleRecord = records.find((r) => r.level === 0) ?? records[0];
    if (!titleRecord) return { ...base, status: 'unresolved', href: null, target: null, diagnostics: ['文档内没有任何锚点'] };
    return linkedResult(base, entry, scope, key, [titleRecord], titleRecord, 'document-title');
  }

  const candidates = records.filter((r) => r.key === key && r.visibility !== 'cut');
  if (candidates.length === 0) {
    return {
      ...base,
      status: 'unresolved',
      href: null,
      target: null,
      diagnostics: [`文档 ${scope.docId} 内找不到归一化锚点键 "${key}"（原始片段：${parsed.fragmentRaw}）`],
    };
  }

  if (candidates.length === 1) {
    return linkedResult(base, entry, scope, key, candidates, candidates[0], 'unique-key');
  }

  // 同名/重复标题：用目录层级路径消歧。
  const scored = candidates
    .map((record) => ({ record, score: scorePathMatch(entry.tocPath, record.path) }))
    .sort((x, y) => y.score - x.score);
  const best = scored[0];
  const second = scored[1];
  if (!best || best.score <= 0 || (second && Math.abs(best.score - second.score) < 1e-9)) {
    return {
      ...base,
      status: 'ambiguous',
      href: null,
      target: null,
      candidates: candidates.map((c) => c.blockId),
      diagnostics: [
        `文档 ${scope.docId} 内锚点键 "${key}" 命中 ${candidates.length} 个正文块，目录路径无法唯一消歧`,
        ...scored.map((s) => `${s.record.blockId} score=${s.score} path=${s.record.path.join(' > ')}`),
      ],
    };
  }
  return linkedResult(base, entry, scope, key, candidates, best.record, 'path-disambiguated', {
    pathScore: best.score,
    candidateBlockIds: candidates.map((c) => c.blockId),
    scores: scored.map((s) => ({ blockId: s.record.blockId, score: s.score })),
  });
}

function linkedResult(base, entry, scope, key, candidates, target, matchedBy, extra = {}) {
  return {
    ...base,
    status: 'linked',
    docId: scope.docId,
    scopeBy: scope.scopeBy,
    anchorKey: key,
    matchedBy,
    candidateCount: candidates.length,
    target: { docId: target.docId, blockId: target.blockId, text: target.text, path: target.path },
    href: null, // 由公开模型统一铸造为安全的同导出相对地址
    diagnostics: [],
    ...extra,
  };
}

/**
 * 为每个文档的公开标题分配页面内唯一的公开片段 id。
 * 归一化键唯一时直接使用；重复键按正文出现次序追加 `--occN`，保证链接不歧义。
 */
export function assignPublicIds(bundle, index) {
  const publicIdByBlock = new Map();
  for (const doc of bundle.documents ?? []) {
    const records = (index.recordsByDoc.get(doc.docId) ?? []).filter((r) => r.visibility !== 'cut');
    const seen = new Map();
    for (const record of records) {
      const count = seen.get(record.key) ?? 0;
      seen.set(record.key, count + 1);
      const publicId = count === 0 ? record.key : `${record.key}--occ${count + 1}`;
      publicIdByBlock.set(record.blockId, publicId);
    }
  }
  return publicIdByBlock;
}

/** 构造公开目录模型：保留项铸造为同导出相对链接，裁撤项 href=null（只留文字）。 */
export function buildPublicToc(bundle, results, publicIdByBlock, prefix = 'documents/') {
  const docById = new Map((bundle.documents ?? []).map((d) => [d.docId, d]));
  return (bundle.toc ?? []).map((entry) => {
    const result = results.get(entry.no);
    const common = { no: entry.no, text: entry.text, groupDocId: entry.groupDocId, tags: entry.tags ?? [] };
    if (!result || result.status === 'cut') {
      return { ...common, kind: 'text', href: null, cutSectionId: entry.cutSectionId ?? null };
    }
    if (result.status !== 'linked' || !result.target) {
      // 解析失败的条目不允许进入公开目录为可点击链接（应由回放核验拦截）。
      return { ...common, kind: 'text', href: null, unresolved: true };
    }
    const doc = docById.get(result.docId);
    const publicId = publicIdByBlock.get(result.target.blockId);
    const href = `${prefix}${doc.fileName}#${encodeURIComponent(publicId)}`;
    return {
      ...common,
      kind: 'link',
      href,
      target: { docId: result.docId, blockId: result.target.blockId, publicId },
      matchedBy: result.matchedBy,
    };
  });
}

/* ---------------- 公开副本 HTML 序列化（仅输出最小必要内容） ---------------- */

function renderBlock(block, publicIdByBlock) {
  if (block.type === 'paragraph') {
    return `  <p>${escapeHtml(block.text)}</p>\n`;
  }
  if (block.type === 'doc-title') {
    const id = publicIdByBlock.get(block.blockId);
    return `  <h1 class="doc-title"${id ? ` id="${escapeHtml(id)}"` : ''}>${escapeHtml(block.text)}</h1>\n`;
  }
  const level = Math.min(Math.max(block.level ?? 2, 1), 6);
  const id = publicIdByBlock.get(block.blockId);
  return `  <h${level}${id ? ` id="${escapeHtml(id)}"` : ''}>${escapeHtml(block.text)}</h${level}>\n`;
}

export function renderDocPage(bundle, doc, publicIdByBlock) {
  const blocks = (doc.blocks ?? []).filter((b) => (b.visibility ?? 'public') !== 'cut');
  const body = blocks.map((b) => renderBlock(b, publicIdByBlock)).join('');
  return `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>${escapeHtml(doc.title)} · 企业手册公开节选</title>
  <link rel="stylesheet" href="../assets/public.css">
</head>
<body>
  <header class="doc-header">
    <p class="crumb"><a href="../index.html">← 返回公开节选目录</a></p>
    <p class="doc-meta">同一次导出内文档 · ${escapeHtml(doc.docId)}</p>
  </header>
  <main class="doc-body">
${body}  </main>
  <footer class="doc-footer">企业手册公开节选（合成样例，仅用于本地锚点回放核验）</footer>
</body>
</html>
`;
}

export function renderPublicIndex(bundle, tocItems) {
  const docById = new Map((bundle.documents ?? []).map((d) => [d.docId, d]));
  const groups = [];
  for (const item of tocItems) {
    let group = groups.find((g) => g.docId === item.groupDocId);
    if (!group) {
      const doc = docById.get(item.groupDocId);
      group = { docId: item.groupDocId, title: doc?.title ?? item.groupDocId, items: [] };
      groups.push(group);
    }
    group.items.push(item);
  }

  const sections = groups
    .map((g) => {
      const rows = g.items
        .map((item) => {
          if (item.kind === 'link') {
            return `      <li class="toc-item toc-link"><a href="${escapeHtml(item.href)}">${escapeHtml(item.text)}</a></li>`;
          }
          return `      <li class="toc-item toc-cut"><span class="toc-text">${escapeHtml(item.text)}</span></li>`;
        })
        .join('\n');
      return `  <section class="toc-group" data-doc="${escapeHtml(g.docId)}">
    <h2 class="toc-group-title">${escapeHtml(g.title)}</h2>
    <ol class="toc-list">
${rows}
    </ol>
  </section>`;
    })
    .join('\n');

  return `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>企业手册公开节选 · 目录（32 组回放样例）</title>
  <link rel="stylesheet" href="assets/public.css">
</head>
<body>
  <header class="public-header">
    <h1>企业手册公开节选</h1>
    <p class="subtitle">合成导出样例 ${escapeHtml(bundle.export?.bundleId ?? '')} · 目录共 ${tocItems.length} 项 · 保留锚点链接 ${tocItems.filter((i) => i.kind === 'link').length} 项 · 裁撤章节仅保留文字 ${tocItems.filter((i) => i.kind === 'text').length} 项</p>
  </header>
  <nav class="public-toc" aria-label="公开节选目录">
${sections}
  </nav>
  <footer class="public-footer">本页为本地合成样例的公开副本；所有链接均指向同一次导出内的锚点。</footer>
</body>
</html>
`;
}

/** 一次性完成：建索引 → 解析全部目录项 → 分配公开 id → 生成公开产物文件列表。 */
export function repairExport(bundle) {
  const index = buildAnchorIndex(bundle);
  const results = new Map();
  for (const entry of bundle.toc ?? []) {
    results.set(entry.no, resolveEntry(entry, bundle, index));
  }
  const publicIdByBlock = assignPublicIds(bundle, index);
  const tocItems = buildPublicToc(bundle, results, publicIdByBlock);

  const files = [{ path: 'index.html', content: renderPublicIndex(bundle, tocItems) }];
  for (const doc of bundle.documents ?? []) {
    files.push({
      path: `documents/${doc.fileName}`,
      content: renderDocPage(bundle, doc, publicIdByBlock),
    });
  }

  return { index, results, publicIdByBlock, tocItems, files };
}
