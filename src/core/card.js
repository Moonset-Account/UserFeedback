// 公开错误卡模型：把归因结果变成对外展示的卡片数据。
// 关键：生成“无原稿”卡片的路径不接收 SourceStore，也不会触发任何原稿读取。

/**
 * 原稿来源 → 业务单元标签。合成样例中 sources 为 jia.js / yi.js，
 * 分别对应题面的甲、乙两个原始单元。
 */
export const UNIT_LABELS = Object.freeze({
  'jia.js': { unitId: 'jia', label: '甲单元', name: 'jia.js', bytes: 128 },
  'yi.js': { unitId: 'yi', label: '乙单元', name: 'yi.js', bytes: 128 },
});

export function unitLabelForSource(source) {
  return UNIT_LABELS[source] ?? { unitId: 'unknown', label: source || '未知来源', name: source, bytes: null };
}

/**
 * 构建公开错误卡（纯数据，不读原稿正文）。
 *
 * @param {Object} params
 * @param {{generatedLine:number, generatedColumn:number, scenario?:string, message?:string}} params.frame
 * @param {ReturnType<import('./resolver.js').resolveFrame>} params.resolution
 * @returns {Object} 卡片视图模型
 */
export function buildPublicCard({ frame, resolution }) {
  const generatedLocation = `${frame.generatedLine}:${frame.generatedColumn}`;

  if (resolution.status === 'no-original') {
    const range = resolution.interval;
    const rangeText =
      range.end === null
        ? `生成列 ${range.start}–行尾`
        : `生成列 ${range.start}–${range.end - 1}（区间 [${range.start}, ${range.end})）`;
    return {
      cardKind: 'no-original',
      scenario: frame.scenario ?? null,
      title: '无原稿',
      badge: '无原稿',
      headline: '堆栈位于自动包装段，SourceMap 显式标记该区间无原稿',
      message:
        '该帧不对应甲、乙任何原始单元的行；错误卡按“无原稿”展示，' +
        '不会借用前一条业务语句的位置，也不读取任何原稿正文。',
      generatedLocation,
      noOriginalRange: {
        start: range.start,
        end: range.end,
        text: rangeText,
        reason: resolution.noOriginalReason,
      },
      originalLocation: null,
      unit: null,
      sourceRead: false,
      snippet: null,
    };
  }

  if (resolution.status === 'original') {
    const unit = unitLabelForSource(resolution.source);
    return {
      cardKind: 'original',
      scenario: frame.scenario ?? null,
      title: `${unit.label} · 第 ${resolution.sourceLine} 行`,
      badge: unit.label,
      headline: `准确落回${unit.label}原稿行`,
      message: `堆栈生成位置 ${generatedLocation} 落在 ${resolution.source} 映射区间内。`,
      generatedLocation,
      originalLocation: {
        source: resolution.source,
        unitId: unit.unitId,
        unitLabel: unit.label,
        line: resolution.sourceLine,
        column: resolution.sourceColumn,
        text: `${resolution.source}:${resolution.sourceLine}`,
      },
      noOriginalRange: null,
      unit,
      sourceRead: false,
      snippet: null,
    };
  }

  // before-first / empty-line：合成样例不会出现，防御性兜底为“无原稿/无法映射”，
  // 绝不向前猜测业务位置。
  return {
    cardKind: 'unmapped',
    scenario: frame.scenario ?? null,
    title: '无原稿',
    badge: '未映射',
    headline: '该堆栈位置不在任何 SourceMap segment 覆盖范围内',
    message: `生成位置 ${generatedLocation}（${resolution.status}）无法归因，按无原稿处理。`,
    generatedLocation,
    noOriginalRange: null,
    originalLocation: null,
    unit: null,
    sourceRead: false,
    snippet: null,
    fallbackStatus: resolution.status,
  };
}

/**
 * 为“原始”卡片附加内部详情摘录（会触发 SourceStore 懒读取并记账）。
 * 仅在内部诊断视图显式调用；公开错误卡默认不调用。
 * @param {Object} card buildPublicCard 的返回
 * @param {import('./source-store.js').SourceStore} store
 */
export async function attachInternalSnippet(card, store) {
  if (card.cardKind !== 'original' || !card.originalLocation) {
    return card;
  }
  const { source, line } = card.originalLocation;
  const result = await store.readLine(source, line);
  card.snippet = { line: result.lineNo, text: result.lineText };
  card.sourceRead = true;
  return card;
}

/**
 * 生成“旧逻辑对照卡”数据：展示修复前会借用的位置（仅用于核验台对比）。
 */
export function buildBuggyComparison({ frame, buggy }) {
  if (buggy.status !== 'borrowed-original') {
    return { applicable: false };
  }
  const unit = unitLabelForSource(buggy.source);
  return {
    applicable: true,
    wrongLocation: `${buggy.source}:${buggy.sourceLine}`,
    wrongUnitLabel: unit.label,
    borrowedSegmentColumn: buggy.borrowedSegmentColumn,
    explanation:
      '旧逻辑跳过无原稿 segment 后，取了列号最近的带原稿段，' +
      `于是把包装段位置 ${frame.generatedColumn} 借到了 ${buggy.source}:${buggy.sourceLine}。`,
  };
}
