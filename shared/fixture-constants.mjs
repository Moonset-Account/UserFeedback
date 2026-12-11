// 合成题面的唯一事实来源（single source of truth）。
// 所有指纹、稿号、线程入口、生成行号、合成标记均为本任务随附的虚构样例，
// 不对应任何真实站点、仓库或人员；只允许在 localhost 本地流程中使用。

export const HEADLINE_GENERATED_LINE = 42;

// 字节预算：两个版本各 1 KiB 定位资料，回放时合计最多取 2 KiB。
export const LOCATION_BUDGET = Object.freeze({
  perMapMaxBytes: 1024,
  totalMaxBytes: 2048,
});

// 37 条回放报告的规模约束（由 scripts/build-fixtures.mjs 保证）。
export const REPLAY_FIXTURE = Object.freeze({
  totalRecords: 37,
  uniqueTriples: 16,
  duplicateDeliveries: 21,
  shuffleSeed: 20261211,
});

// 合成源稿中的“私有正文标记”。任何外发报告都不得包含这些串或源稿正文。
export const DRAFT_CANARIES = Object.freeze([
  'CANARY_JIA_7f3a91e0a2_PRIVATE_BODY',
  'CANARY_YI_2b8d55f7c1_PRIVATE_BODY',
]);

// 两个故意同入口、同生成行（42）抛错的版本；对应内部稿号不同。
export const BUILDS = Object.freeze([
  Object.freeze({
    id: 'A',
    label: '构建 A',
    fp: 'fp-A-7c4a91e0a2',
    draftId: 'DRAFT-JIA',
    draftLabel: '原稿甲（合成）',
    draftFile: 'jia.txt',
    mapFile: 'build-a.map.json',
    mapUrl: '/internal/maps/build-a.map.json',
    draftUrl: '/internal/drafts/jia.txt',
    workerUrl: '/web/workers/thumb-a.bundle.js',
    mainUrl: '/web/mains/main-a.bundle.js',
  }),
  Object.freeze({
    id: 'B',
    label: '构建 B',
    fp: 'fp-B-2b8d55f7c1',
    draftId: 'DRAFT-YI',
    draftLabel: '原稿乙（合成）',
    draftFile: 'yi.txt',
    mapFile: 'build-b.map.json',
    mapUrl: '/internal/maps/build-b.map.json',
    draftUrl: '/internal/drafts/yi.txt',
    workerUrl: '/web/workers/thumb-b.bundle.js',
    mainUrl: '/web/mains/main-b.bundle.js',
  }),
]);

export const BUILD_BY_FP = Object.freeze(
  new Map(BUILDS.map((b) => [b.fp, b])),
);

// 同名动作陷阱：worker 线程入口与主线程动作都叫 renderThumbnail，
// 且 headline 行号都被故意设为 42；归属必须用“指纹 + 完整入口 + 生成行”。
export const ENTRIES = Object.freeze({
  workerRender: 'thumb-worker/renderThumbnail',
  workerDecode: 'thumb-worker/decodeFrame',
  workerCompose: 'thumb-worker/composeTiles',
  workerDownscale: 'thumb-worker/downscaleBlock',
  workerEncode: 'thumb-worker/encodeThumb',
  mainRender: 'main/renderThumbnail',
  mainOpen: 'main/openPreview',
  mainSwitch: 'main/switchBuild',
});

// 每个版本的定位行目录：generated (entry,line) -> 内部稿坐标。
// A/B 的入口与生成行完全相同，但稿号与稿内行不同 —— 串版 bug 的根源。
export const LOCATION_ROWS = Object.freeze([
  Object.freeze({
    entry: ENTRIES.workerRender,
    generatedLine: 42,
    A: { draftLine: 7, symbol: 'renderThumbnail' },
    B: { draftLine: 11, symbol: 'renderThumbnail' },
  }),
  Object.freeze({
    entry: ENTRIES.workerDecode,
    generatedLine: 19,
    A: { draftLine: 12, symbol: 'decodeFrame' },
    B: { draftLine: 23, symbol: 'decodeFrame' },
  }),
  Object.freeze({
    entry: ENTRIES.workerCompose,
    generatedLine: 31,
    A: { draftLine: 25, symbol: 'composeTiles' },
    B: { draftLine: 38, symbol: 'composeTiles' },
  }),
  Object.freeze({
    entry: ENTRIES.workerDownscale,
    generatedLine: 8,
    A: { draftLine: 3, symbol: 'downscaleBlock' },
    B: { draftLine: 5, symbol: 'downscaleBlock' },
  }),
  Object.freeze({
    entry: ENTRIES.workerEncode,
    generatedLine: 56,
    A: { draftLine: 60, symbol: 'encodeThumb' },
    B: { draftLine: 74, symbol: 'encodeThumb' },
  }),
  Object.freeze({
    entry: ENTRIES.mainRender,
    generatedLine: 42,
    A: { draftLine: 33, symbol: 'renderThumbnail' },
    B: { draftLine: 47, symbol: 'renderThumbnail' },
  }),
  Object.freeze({
    entry: ENTRIES.mainOpen,
    generatedLine: 12,
    A: { draftLine: 18, symbol: 'openPreview' },
    B: { draftLine: 21, symbol: 'openPreview' },
  }),
  Object.freeze({
    entry: ENTRIES.mainSwitch,
    generatedLine: 27,
    A: { draftLine: 44, symbol: 'switchBuild' },
    B: { draftLine: 52, symbol: 'switchBuild' },
  }),
]);

export function rowKey(entry, line) {
  return `${entry}#${line}`;
}

export function reportKey(report) {
  return `${report.fp}\u0000${report.entry}\u0000${report.line}`;
}
