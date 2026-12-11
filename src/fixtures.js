// src/fixtures.js
// 随题合成的本地样例清单。所有正文均为确定性生成的合成数据，
// 不包含任何真实活动信息、凭据、个人数据，也不引用任何外部资源。
//
// 命名空间与题面/公开样例严格对应：
//   ex-public      公开展览（本届公开资料）
//   ex-public-2025 旧届公开包（第二届公开资料）
//   ex-staff       本场评议包 —— 退场时唯一被删除的独立缓存命名空间
//   ex-stafford    名字相近的另一个活动（Stafford）—— 必须原样保留
//
// 公开样例契约：ex-public / ex-staff / ex-stafford 三个独立命名空间
// 含有“相同相对 URL”，但同一 URL 在各命名空间中的正文互不相同。

export const PUBLIC_CURRENT_ID = 'ex-public';
export const PUBLIC_LEGACY_ID = 'ex-public-2025';
export const REVIEW_NAMESPACE_ID = 'ex-staff';
export const LOOKALIKE_NAMESPACE_ID = 'ex-stafford';

// 题面公开样例点名的三个命名空间（顺序即样例顺序）。
export const SAMPLE_NAMESPACE_IDS = [
  PUBLIC_CURRENT_ID,
  REVIEW_NAMESPACE_ID,
  LOOKALIKE_NAMESPACE_ID,
];

// 样例中三个命名空间共享的核心相对 URL（同一相对路径，不同正文）。
export const SAMPLE_SHARED_PATH = '/hall/notice.txt';

// 三个样例命名空间各自都包含的一组相同相对路径；
// 每个路径在不同命名空间下的字节内容不同，用于验证命名空间隔离与“原字节”。
export const SHARED_HALL_PATHS = [
  '/hall/notice.txt',
  '/hall/agenda.json',
  '/hall/logo.svg',
  '/hall/blob.bin',
];

const encoder = new TextEncoder();

/** 确定性伪字节序列：长度 length，相邻输入种子不同则整体不同。 */
function makePatternBytes(seed, length = 512) {
  const bytes = new Uint8Array(length);
  // 73 与 256 互质，(i*73) & 0xff 在 0..255 上为置换，
  // 因此 512 字节中每个字节值恰好出现两次，可检验 NUL/高位字节的原字节往返。
  for (let i = 0; i < length; i += 1) {
    bytes[i] = (i * 73 + seed * 131) & 0xff;
  }
  return bytes;
}

function lcgFingerprint(seed, n = 6) {
  let state = seed >>> 0;
  const out = [];
  for (let i = 0; i < n; i += 1) {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    out.push(state.toString(16).padStart(8, '0'));
  }
  return out.join('-');
}

function sharedText(path, nsId, seed) {
  const fingerprint = lcgFingerprint(seed);
  if (path === '/hall/notice.txt') {
    return [
      '同源展箱 · 大厅公告（合成样例）',
      `缓存命名空间：${nsId}`,
      `相对 URL：${path}`,
      `正文指纹：${fingerprint}`,
      '',
      `这是「${nsId}」活动自己的公告正文，与其他命名空间在同一相对 URL 下的字节不同。`,
      '退场核验要求：本命名空间若被删除，上述 URL 必须在该命名空间内不可读；',
      '其他命名空间中同路径的副本必须仍能逐字节返回。',
      '',
      '合成数据 · 仅用于 localhost 本地功能验证 · 无真实活动内容',
    ].join('\n');
  }
  if (path === '/hall/agenda.json') {
    return JSON.stringify(
      {
        schema: 'cache-box/synthetic-agenda/v1',
        namespace: nsId,
        relativeUrl: path,
        fingerprint,
        generatedFor: 'same-origin-cache-exit-box',
        agenda: [
          { slot: '09:00', title: `${nsId} 开场（合成）` },
          { slot: '10:30', title: '公开资料巡展（合成）' },
          { slot: '14:00', title: '评议环节（合成）' },
          { slot: '16:30', title: '退场与缓存核验（合成）' },
        ],
      },
      null,
      2,
    ) + '\n';
  }
  if (path === '/hall/logo.svg') {
    const hue = (seed * 47) % 360;
    return [
      '<svg xmlns="http://www.w3.org/2000/svg" width="160" height="96" viewBox="0 0 160 96" role="img">',
      `  <rect width="160" height="96" rx="12" fill="hsl(${hue}, 62%, 92%)"/>`,
      `  <rect x="10" y="10" width="140" height="76" rx="8" fill="hsl(${hue}, 55%, 58%)"/>`,
      `  <text x="80" y="52" text-anchor="middle" font-family="sans-serif" font-size="20" fill="#ffffff">${nsId}</text>`,
      `  <text x="80" y="74" text-anchor="middle" font-family="monospace" font-size="10" fill="#f4f4f5">${path}</text>`,
      '</svg>',
      '',
    ].join('\n');
  }
  throw new Error(`未知共享路径: ${path}`);
}

function sharedEntry(path, nsId, seed) {
  if (path === '/hall/blob.bin') {
    return {
      path,
      contentType: 'application/octet-stream',
      kind: 'bytes',
      bytes: makePatternBytes(seed + 7),
      note: '确定性二进制边界样本（含全部 0x00–0xff 字节值）',
    };
  }
  const contentType =
    path.endsWith('.json') ? 'application/json; charset=utf-8'
    : path.endsWith('.svg') ? 'image/svg+xml; charset=utf-8'
    : 'text/plain; charset=utf-8';
  return {
    path,
    contentType,
    kind: 'text',
    text: sharedText(path, nsId, seed),
  };
}

function htmlPage({ title, nsId, heading, paragraphs, accent }) {
  const body = paragraphs.map((p) => `    <p>${p}</p>`).join('\n');
  return [
    '<!doctype html>',
    '<html lang="zh-CN">',
    '<head>',
    '  <meta charset="utf-8">',
    '  <meta name="viewport" content="width=device-width, initial-scale=1">',
    `  <title>${title}（合成）</title>`,
    '  <style>',
    `    body{font-family:system-ui,-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;max-width:760px;margin:40px auto;padding:0 20px;color:#1f2937}`,
    `    header{border-left:8px solid ${accent};padding:8px 16px;background:#f8fafc;border-radius:0 8px 8px 0}`,
    '    code{background:#eef2ff;padding:2px 6px;border-radius:4px}',
    '  </style>',
    '</head>',
    '<body>',
    `  <header><h1>${heading}</h1><p>命名空间 <code>${nsId}</code> · 合成页面</p></header>`,
    body,
    '</body>',
    '</html>',
    '',
  ].join('\n');
}

function jsonEntry(path, data) {
  return {
    path,
    contentType: 'application/json; charset=utf-8',
    kind: 'text',
    text: JSON.stringify(data, null, 2) + '\n',
  };
}

/**
 * 完整活动清单。顺序固定，便于测试与界面稳定渲染。
 * @type {Array<{id:string,title:string,role:string,survivesAfterExit:boolean,seed:number,description:string,entries:Array}>}
 */
export const NAMESPACES = [
  {
    id: PUBLIC_CURRENT_ID,
    title: '公开展览 · 本届',
    role: 'public-current',
    roleLabel: '保留 · 本届公开',
    survivesAfterExit: true,
    seed: 101,
    description: '本届同源公开展览资料，与评议包共处同一源、不同缓存命名空间。',
    entries: [
      ...SHARED_HALL_PATHS.map((p, i) => sharedEntry(p, PUBLIC_CURRENT_ID, 11 + i)),
      {
        path: '/public/exhibition.html',
        contentType: 'text/html; charset=utf-8',
        kind: 'text',
        text: htmlPage({
          title: '本届公开展览',
          nsId: PUBLIC_CURRENT_ID,
          heading: '本届公开展览（合成）',
          accent: '#2563eb',
          paragraphs: [
            '本页属于 <code>ex-public</code> 缓存命名空间，退场后必须仍可逐字节返回。',
            '展品清单、开放时间与导览均为随题合成内容。',
          ],
        }),
      },
      jsonEntry('/public/catalog.json', {
        namespace: PUBLIC_CURRENT_ID,
        edition: 'current-2026',
        items: [
          { id: 'P-001', title: '同源展箱主视觉（合成）' },
          { id: 'P-002', title: '两届资料对照（合成）' },
          { id: 'P-003', title: '离线缓存演示（合成）' },
        ],
      }),
    ],
  },
  {
    id: PUBLIC_LEGACY_ID,
    title: '公开展览 · 2025 旧届公开包',
    role: 'public-legacy',
    roleLabel: '保留 · 旧届公开包',
    survivesAfterExit: true,
    seed: 202,
    description: '上一届公开资料包；与本届公开包是不同命名空间，退场不得影响它。',
    entries: [
      {
        path: '/archive/2025/index.html',
        contentType: 'text/html; charset=utf-8',
        kind: 'text',
        text: htmlPage({
          title: '2025 旧届公开包',
          nsId: PUBLIC_LEGACY_ID,
          heading: '2025 旧届公开包（合成）',
          accent: '#0d9488',
          paragraphs: [
            '这是两届公开资料中的旧届包，独立命名空间 <code>ex-public-2025</code>。',
            '退场只删除 <code>ex-staff</code>，旧届包的每个 URL 都必须原样可读。',
          ],
        }),
      },
      jsonEntry('/archive/2025/catalog.json', {
        namespace: PUBLIC_LEGACY_ID,
        edition: 'legacy-2025',
        items: [
          { id: 'L-2025-01', title: '2025 开幕回顾（合成）' },
          { id: 'L-2025-02', title: '2025 展品图录（合成）' },
        ],
      }),
      {
        path: '/archive/2025/notice.txt',
        contentType: 'text/plain; charset=utf-8',
        kind: 'text',
        text: [
          '【ex-public-2025】2025 旧届公开包公告（合成）',
          '本命名空间独立于 ex-public 与 ex-staff。',
          '字节指纹：' + lcgFingerprint(202),
          '退场核验后本文件仍应返回完全相同的字节。',
          '',
        ].join('\n'),
      },
    ],
  },
  {
    id: REVIEW_NAMESPACE_ID,
    title: '本场评议包',
    role: 'review',
    roleLabel: '退场对象 · 整命名空间删除',
    survivesAfterExit: false,
    seed: 303,
    description: '本场评议包；一次退场只执行一次 caches.delete("ex-staff")，其全部 URL 随即不可读。',
    entries: [
      ...SHARED_HALL_PATHS.map((p, i) => sharedEntry(p, REVIEW_NAMESPACE_ID, 31 + i)),
      {
        path: '/review/brief.md',
        contentType: 'text/markdown; charset=utf-8',
        kind: 'text',
        text: [
          '# 本场评议包简报（合成）',
          '',
          '- 缓存命名空间：`ex-staff`',
          '- 包含：简报、评分表、评议名单（均为合成占位）',
          '- 退场策略：对命名空间执行**恰好一次**删除，不逐条删 URL，不触碰其他命名空间。',
          '',
          '> 本文件在退场后必须无法从 ex-staff 命名空间读到。',
          '',
        ].join('\n'),
      },
      jsonEntry('/review/scores.json', {
        namespace: REVIEW_NAMESPACE_ID,
        package: 'review-pack-current',
        synthetic: true,
        scores: [
          { id: 'R-01', reviewer: '合成评议员甲', score: 88 },
          { id: 'R-02', reviewer: '合成评议员乙', score: 91 },
          { id: 'R-03', reviewer: '合成评议员丙', score: 85 },
        ],
      }),
      {
        path: '/review/committee.txt',
        contentType: 'text/plain; charset=utf-8',
        kind: 'text',
        text: [
          '【ex-staff】本场评议组名单（全部为合成占位姓名）',
          '评议员 A / B / C —— 仅用于本地缓存字节核验',
          '注意与名字相近的 ex-stafford（Stafford 活动）严格区分。',
          '',
        ].join('\n'),
      },
    ],
  },
  {
    id: LOOKALIKE_NAMESPACE_ID,
    title: 'Stafford 活动（名字相近）',
    role: 'lookalike',
    roleLabel: '保留 · 近名活动',
    survivesAfterExit: true,
    seed: 404,
    description: 'id 与 ex-staff 前缀相近的另一个活动 ex-stafford；删除必须按完整命名空间名精确匹配。',
    entries: [
      ...SHARED_HALL_PATHS.map((p, i) => sharedEntry(p, LOOKALIKE_NAMESPACE_ID, 41 + i)),
      {
        path: '/stafford/event.html',
        contentType: 'text/html; charset=utf-8',
        kind: 'text',
        text: htmlPage({
          title: 'Stafford 活动',
          nsId: LOOKALIKE_NAMESPACE_ID,
          heading: 'Stafford 同城活动（合成）',
          accent: '#b45309',
          paragraphs: [
            '本活动命名空间为 <code>ex-stafford</code>，仅因名字与 <code>ex-staff</code> 相近而成为边界样本。',
            '退场按完整 id 精确删除，<code>ex-stafford</code> 的全部 URL 必须原字节保留。',
          ],
        }),
      },
      jsonEntry('/stafford/roster.json', {
        namespace: LOOKALIKE_NAMESPACE_ID,
        event: 'stafford-synthetic',
        participants: ['合成参与者 S1', '合成参与者 S2'],
      }),
    ],
  },
];

const namespaceById = new Map(NAMESPACES.map((ns) => [ns.id, ns]));

export function getNamespace(id) {
  return namespaceById.get(id) ?? null;
}

/** 返回条目的期望字节（text 经 UTF-8 编码，bytes 原样返回）。 */
export function entryBytes(entry) {
  if (entry.kind === 'bytes') return entry.bytes;
  return encoder.encode(entry.text);
}

/** 以当前源把相对路径解析为绝对 URL；注入 origin 时可在 Node 测试中使用。 */
export function absoluteUrl(path, origin = 'http://localhost') {
  return new URL(path, origin).href;
}

/** 清单总字节数（用于数据最小化/性能面板）。 */
export function manifestByteSize(manifest = NAMESPACES) {
  let total = 0;
  let count = 0;
  for (const ns of manifest) {
    for (const entry of ns.entries) {
      total += entryBytes(entry).length;
      count += 1;
    }
  }
  return { namespaces: manifest.length, entries: count, bytes: total };
}

/**
 * 退场计划（纯逻辑，便于 Node 单测）：
 * 一次退场 = 对恰好一个命名空间执行一次删除；目标固定为当前评议包。
 */
export function planExit(manifest = NAMESPACES) {
  const targets = manifest.filter((ns) => ns.exitTarget === true || ns.id === REVIEW_NAMESPACE_ID);
  if (targets.length !== 1) {
    throw new Error(`退场目标必须恰好一个，实际为 ${targets.map((t) => t.id).join(',') || '无'}`);
  }
  const target = targets[0];
  const survivors = manifest.filter((ns) => ns.id !== target.id).map((ns) => ns.id);
  return {
    operation: 'cache-storage.delete-namespace',
    deleteCalls: 1,
    targetNamespace: target.id,
    targetPaths: target.entries.map((e) => e.path),
    survivorNamespaces: survivors,
    rule: '仅调用一次 caches.delete(targetNamespace)；不逐 URL 删除，不删除/重建其他命名空间。',
  };
}
