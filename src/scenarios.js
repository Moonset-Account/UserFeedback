/**
 * scenarios.js — 全部使用确定性合成输入，不依赖任何外部数据或网络。
 *
 * 场景与题面数字的对应关系：
 *  - canonical96：一次从上到下经过全部 32 个目标的拖动，共 96 条移动记录，
 *    按 3 个刷新窗口到达（每窗 32 条）。旧实现每条记录写一次 → 96 次位置写入；
 *    合并实现每窗只写最后落点 → 3 次写入；经过序列为 T01..T32 且顺序完整。
 *  - multiSweep96：3 个窗口各自完整扫过 32 个目标（每窗 32 条关键记录），
 *    用于覆盖“每个窗口都经过一遍 32 目标”的另一种读法：96 次经过、写入仍为 3。
 *  - gap / gapLanding / jump / reverse / backForth / burst：边界与性能场景。
 */

import {
  CANONICAL_RECORDS_PER_WINDOW,
  CANONICAL_TOTAL_RECORDS,
  CANONICAL_WINDOWS,
  gapCenterY,
} from './drag-core.js';

const X_CENTER = (geometry) => geometry.width / 2;
const TOP_MARGIN_Y = 8; // 位于 padTop=24 之内、T01 上方的无命中区
const bottomMarginY = (geometry) => geometry.contentHeight - 8;

/** 线性生成一段单调扫掠记录。points 为记录条数；返回 [{x,y},...]（含首尾）。 */
function linearSweep(geometry, { count, fromY, toY, x = X_CENTER(geometry) }) {
  const records = [];
  const denom = count - 1;
  for (let i = 0; i < count; i += 1) {
    const t = denom === 0 ? 0 : i / denom;
    records.push({ x, y: fromY + (toY - fromY) * t });
  }
  return records;
}

/**
 * 题面主场景：3 窗口 × 32 条记录 = 96 条，单趟经过 32 个目标。
 * 记录在时间上均匀分布于整段轨道；判定使用线段扫掠，
 * 所以即使采样间距大于某些目标高度（最小高度 20px、采样间距约 20px）也不会漏目标。
 */
export function buildCanonical96(geometry) {
  const fromY = TOP_MARGIN_Y;
  const toY = bottomMarginY(geometry);
  const all = linearSweep(geometry, {
    count: CANONICAL_TOTAL_RECORDS,
    fromY,
    toY,
  });
  /** @type {Array<Array<{x:number,y:number}>>} */
  const windows = [];
  for (let w = 0; w < CANONICAL_WINDOWS; w += 1) {
    windows.push(
      all.slice(
        w * CANONICAL_RECORDS_PER_WINDOW,
        (w + 1) * CANONICAL_RECORDS_PER_WINDOW,
      ),
    );
  }
  return {
    id: 'canonical96',
    label: '复现题面：3 窗口 × 32 条记录 = 96 条',
    windows,
    start: { x: X_CENTER(geometry), y: 0 },
    expect: {
      totalRecords: CANONICAL_TOTAL_RECORDS,
      windows: CANONICAL_WINDOWS,
      recordsPerWindow: CANONICAL_RECORDS_PER_WINDOW,
      fixedWrites: CANONICAL_WINDOWS,
      naiveWrites: CANONICAL_TOTAL_RECORDS,
      crossingIds: geometry.targets.map((t) => t.id),
    },
  };
}

/**
 * 三趟连续扫过全部 32 目标（下 → 上 → 下），每趟 32 条记录、对应一个刷新窗口：
 * 共 96 条记录、96 次目标经过（序列 T01..T32, T32..T01, T01..T32），
 * 合并写入仍为 3。窗口接缝处首尾坐标相同，是一条连续拖动路径。
 */
export function buildTripleSweep96(geometry) {
  const x = X_CENTER(geometry);
  const topY = TOP_MARGIN_Y;
  const bottomY = bottomMarginY(geometry);
  const down = linearSweep(geometry, { count: geometry.count, fromY: topY, toY: bottomY });
  const up = linearSweep(geometry, { count: geometry.count, fromY: bottomY, toY: topY });
  const windows = [down, up, down.map((r) => ({ ...r }))];
  const onePass = geometry.targets.map((t) => t.id);
  return {
    id: 'triple-sweep-96',
    label: '三趟连续扫 32 目标（96 次经过，顺序全保留）',
    windows,
    start: { x, y: topY },
    expect: {
      totalRecords: CANONICAL_WINDOWS * geometry.count,
      windows: CANONICAL_WINDOWS,
      fixedWrites: CANONICAL_WINDOWS,
      naiveWrites: CANONICAL_WINDOWS * geometry.count,
      crossingIds: [...onePass, ...[...onePass].reverse(), ...onePass],
    },
  };
}

/**
 * 边界场景：T01 中心 → 第一道缝隙中心 → T02 中心，全部发生在一个刷新窗口内。
 * 缝隙处命中必须为 null（无命中），而 T01、T02 两次经过顺序保留，只写 1 次。
 */
export function buildGapCrossing(geometry) {
  const x = X_CENTER(geometry);
  const gapY = gapCenterY(geometry, 0);
  const records = [
    { x, y: geometry.targets[0].centerY },
    { x, y: gapY },
    { x, y: geometry.targets[1].centerY },
  ];
  return {
    id: 'gap-crossing',
    label: '边界：跨过缝隙返回无命中',
    windows: [records],
    start: { x, y: 0 },
    gapPoints: [{ gapIndex: 0, y: gapY }],
    expect: {
      totalRecords: 3,
      windows: 1,
      fixedWrites: 1,
      naiveWrites: 3,
      crossingIds: ['T01', 'T02'],
      gapHitIds: [null],
    },
  };
}

/**
 * 关键边界场景：一个窗口内依次经过 T01/T02/T03，最后一条记录停在
 * T03 与 T04 之间的缝隙里。屏上最后落点是“无命中”，
 * 但中间经过的 T01/T02/T03 必须全部保留；合并写入只有 1 次。
 */
export function buildGapLanding(geometry) {
  const x = X_CENTER(geometry);
  const gapY = gapCenterY(geometry, 2); // T03(index 2) 与 T04(index 3) 之间
  const records = [
    { x, y: geometry.targets[0].centerY },
    { x, y: geometry.targets[1].centerY },
    { x, y: geometry.targets[2].centerY },
    { x, y: gapY },
  ];
  return {
    id: 'gap-landing',
    label: '边界：最后落点在缝隙（中途目标不丢）',
    windows: [records],
    start: { x, y: 0 },
    gapPoints: [{ gapIndex: 2, y: gapY }],
    expect: {
      totalRecords: 4,
      windows: 1,
      fixedWrites: 1,
      naiveWrites: 4,
      crossingIds: ['T01', 'T02', 'T03'],
      finalHitId: null,
    },
  };
}

/**
 * 边界场景：一个窗口只有两条记录，单段线段从轨道顶部直穿到底部，
 * 一次扫过全部 32 个目标。合并后只写 1 次，但经过序列必须是完整 T01..T32。
 */
export function buildJumpSweep(geometry) {
  const x = X_CENTER(geometry);
  const records = [
    { x, y: TOP_MARGIN_Y },
    { x, y: bottomMarginY(geometry) },
  ];
  return {
    id: 'jump-sweep',
    label: '边界：单条线段跨越 32 目标',
    windows: [records],
    start: { x, y: 0 },
    expect: {
      totalRecords: 2,
      windows: 1,
      fixedWrites: 1,
      naiveWrites: 2,
      crossingIds: geometry.targets.map((t) => t.id),
    },
  };
}

/** 反向拖动：96 条记录自底向上，经过顺序必须是 T32..T01；起始点在底部无命中区。 */
export function buildReverse96(geometry) {
  const x = X_CENTER(geometry);
  const canonical = buildCanonical96(geometry);
  const reversedAll = canonical.windows.flat().reverse();
  /** @type {Array<Array<{x:number,y:number}>>} */
  const windows = [];
  for (let w = 0; w < CANONICAL_WINDOWS; w += 1) {
    windows.push(
      reversedAll.slice(
        w * CANONICAL_RECORDS_PER_WINDOW,
        (w + 1) * CANONICAL_RECORDS_PER_WINDOW,
      ),
    );
  }
  return {
    id: 'reverse-96',
    label: '反向拖动：T32 → T01',
    windows,
    start: { x, y: bottomMarginY(geometry) },
    expect: {
      totalRecords: CANONICAL_TOTAL_RECORDS,
      windows: CANONICAL_WINDOWS,
      recordsPerWindow: CANONICAL_RECORDS_PER_WINDOW,
      fixedWrites: CANONICAL_WINDOWS,
      naiveWrites: CANONICAL_TOTAL_RECORDS,
      crossingIds: [...geometry.targets.map((t) => t.id)].reverse(),
    },
  };
}

/**
 * 往返场景：T01 → 缝隙 → T02 → 缝隙 → T01，一个窗口内完成。
 * 每次进入目标都算一次经过，序列应为 T01,T02,T01（重复编号也保留）。
 */
export function buildBackForth(geometry) {
  const x = X_CENTER(geometry);
  const gap0 = gapCenterY(geometry, 0);
  const records = [
    { x, y: geometry.targets[0].centerY },
    { x, y: gap0 },
    { x, y: geometry.targets[1].centerY },
    { x, y: gap0 },
    { x, y: geometry.targets[0].centerY },
  ];
  return {
    id: 'back-forth',
    label: '边界：往返经过保留每一次（T01,T02,T01）',
    windows: [records],
    start: { x, y: 0 },
    expect: {
      totalRecords: 5,
      windows: 1,
      fixedWrites: 1,
      naiveWrites: 5,
      crossingIds: ['T01', 'T02', 'T01'],
    },
  };
}

/** 性能/合并压力场景：单个刷新窗口内 1000 条记录，写入仍只有 1 次，经过仍为 32。 */
export function buildBurst(geometry, count = 1000) {
  const records = linearSweep(geometry, {
    count,
    fromY: TOP_MARGIN_Y,
    toY: bottomMarginY(geometry),
  });
  return {
    id: 'burst-1000',
    label: `性能：单窗口 ${count} 条记录`,
    windows: [records],
    start: { x: X_CENTER(geometry), y: 0 },
    expect: {
      totalRecords: count,
      windows: 1,
      fixedWrites: 1,
      naiveWrites: count,
      crossingIds: geometry.targets.map((t) => t.id),
    },
  };
}

export const SCENARIO_BUILDERS = {
  canonical: buildCanonical96,
  'triple-sweep': buildTripleSweep96,
  gap: buildGapCrossing,
  'gap-landing': buildGapLanding,
  jump: buildJumpSweep,
  reverse: buildReverse96,
  backforth: buildBackForth,
  burst: buildBurst,
};

/** 供 UI 按钮使用的场景清单（key 与 data-action 对应，reset 除外）。 */
export const SCENARIO_MENU = [
  { key: 'canonical', action: 'canonical', label: '复现题面：3 窗口 · 96 条记录', primary: true },
  { key: 'triple-sweep', action: 'triple-sweep', label: '三趟连续扫 32 目标（96 次经过全保留）' },
  { key: 'gap', action: 'gap', label: '边界：跨缝隙 → 无命中' },
  { key: 'gap-landing', action: 'gap-landing', label: '边界：末落点在缝隙（中途目标全保留）' },
  { key: 'jump', action: 'jump', label: '边界：单段跨越 32 目标' },
  { key: 'reverse', action: 'reverse', label: '反向：T32 → T01' },
  { key: 'backforth', action: 'backforth', label: '往返：重复经过每次都保留' },
  { key: 'burst', action: 'burst', label: '性能：单窗口 1000 条记录' },
];
