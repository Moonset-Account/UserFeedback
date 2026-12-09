// =============================================================================
// tests/fixtures.mjs —— 测试专用合成夹具（与随题样例同样只使用本地构造数据）
// =============================================================================

import { SAMPLE_DATA } from '../src/data/sample.js';

export const cloneSample = () => structuredClone(SAMPLE_DATA);

/** 空节选：没有任何段落 / 复词 / 授权。 */
export function emptyData() {
  return {
    meta: { id: 'fixture-empty', expectedOccurrences: 0, expectedSplit: 0 },
    internalTable: {},
    excerpt: [],
    grants: [],
    internalCanaries: { marker: 'FIXTURE-EMPTY-CANARY' }
  };
}

/** 单处复词的最小合法样例，mode 决定授权。 */
export function singleOccurrenceData(mode = 'whole') {
  return {
    meta: { id: `fixture-single-${mode}`, expectedOccurrences: 1, expectedSplit: mode === 'split' ? 1 : 0 },
    internalTable: structuredClone(SAMPLE_DATA.internalTable),
    excerpt: [[{ kind: 'word', occ: 'o01', key: 'seibutsu' }]],
    grants: [{ occ: 'o01', mode }],
    internalCanaries: SAMPLE_DATA.internalCanaries
  };
}

/** 含合成敌对文本片段的夹具：用于验证转义 / 文本节点处理（防御性验证，非漏洞利用）。 */
export function hostileTextData() {
  return {
    meta: { id: 'fixture-hostile-text', expectedOccurrences: 0, expectedSplit: 0 },
    internalTable: {},
    excerpt: [
      [
        {
          kind: 'text',
          text: '<img src=x onerror="alert(1)">&\'"<b>x</b>'
        }
      ]
    ],
    grants: [],
    internalCanaries: { marker: 'FIXTURE-HOSTILE-CANARY' }
  };
}

const STRESS_KEYS = [
  'seibutsu', 'gakkou', 'nihon', 'shinbun', 'kagaku',
  'densha', 'tosho', 'tenki', 'sensei', 'jikan'
];

/** 压力夹具：n 个复词位置，交替整词 / 分读，按每段 100 个分段。 */
export function stressData(n = 1200) {
  const excerpt = [];
  const grants = [];
  const perParagraph = 100;
  for (let i = 0; i < n; i += 1) {
    const occ = `p${String(i + 1).padStart(4, '0')}`;
    const key = STRESS_KEYS[i % STRESS_KEYS.length];
    const mode = i % 2 === 0 ? 'whole' : 'split';
    grants.push({ occ, mode });
    const paragraphIndex = Math.floor(i / perParagraph);
    while (excerpt.length <= paragraphIndex) excerpt.push([]);
    excerpt[paragraphIndex].push({ kind: 'word', occ, key });
  }
  return {
    meta: { id: `fixture-stress-${n}`, expectedOccurrences: n, expectedSplit: Math.floor(n / 2) },
    internalTable: structuredClone(SAMPLE_DATA.internalTable),
    excerpt,
    grants,
    internalCanaries: SAMPLE_DATA.internalCanaries
  };
}

/** 递归收集节选中的 word 片段（保持顺序）。 */
export function collectWordSegments(data) {
  const words = [];
  for (const paragraph of data.excerpt ?? []) {
    for (const segment of paragraph ?? []) {
      if (segment && segment.kind === 'word') words.push(segment);
    }
  }
  return words;
}
