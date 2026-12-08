/**
 * 题面场景建模。
 *
 * 场景一（样本，数字必须与题面一致）：
 *   - 32 块 = 8 列 × 4 行，每块 64 字节；
 *   - 三轮，每轮各看一遍全部 32 块（共 96 次显示）；
 *   - 仅中间一轮有 1/4 坐标（8 块：x=3,4 两列 × 4 行）换成新版本 v2；
 *   - 第 1、3 轮这些坐标都是旧版本 v1（即同一坐标新旧版本交替出现）。
 *
 * 场景二（泛化要求）：
 *   - 45 块 = 9 列 × 5 行；
 *   - 访问顺序改为“平移扫描顺序”：每轮扫描起点随水平平移量旋转，
 *     并配合蛇形方向，三轮顺序互不相同且都是 45 个坐标的排列；
 *   - 中间一轮 12 块（4×3 连续区域）换 v2，第三轮回到 v1。
 */

import { TILE_BYTE_LENGTH, tileKey } from './tiles.js';

/** 标准行优先顺序。 */
export function rowMajorOrder(cols, rows) {
  const order = [];
  for (let y = 0; y < rows; y += 1) {
    for (let x = 0; x < cols; x += 1) {
      order.push({ x, y });
    }
  }
  return order;
}

/**
 * 平移访问顺序：每一行的列扫描从 panX 开始、按模 cols 旋转，
 * 可叠加蛇形往返。返回的数组恰好包含全部坐标一次（是一个排列）。
 */
export function pannedScanOrder(cols, rows, panX = 0, { snake = false } = {}) {
  const order = [];
  for (let y = 0; y < rows; y += 1) {
    const xs = [];
    for (let k = 0; k < cols; k += 1) {
      xs.push((panX + k) % cols);
    }
    if (snake && y % 2 === 1) xs.reverse();
    for (const x of xs) order.push({ x, y });
  }
  return order;
}

function withVersion(order, versionFor) {
  return order.map((coord) => ({ coord: { x: coord.x, y: coord.y }, version: versionFor(coord) }));
}

function buildSample32() {
  const cols = 8;
  const rows = 4;
  const switched = new Set();
  // 中间轮换版本的 1/4：x=3、4 两列，共 2×4 = 8 块。
  for (let y = 0; y < rows; y += 1) {
    for (const x of [3, 4]) switched.add(`${x},${y}`);
  }

  const allV1 = () => 1;
  const middleVersion = (c) => (switched.has(`${c.x},${c.y}`) ? 2 : 1);

  const base = rowMajorOrder(cols, rows);
  return {
    id: 'tiles-32',
    title: '样本一：32 块 · 三轮 · 中间轮 1/4 换版本',
    cols,
    rows,
    tileByteLength: TILE_BYTE_LENGTH,
    switchCount: switched.size,
    switchCoords: [...switched].map((s) => {
      const [x, y] = s.split(',').map(Number);
      return { x, y };
    }),
    rounds: [
      {
        name: '第 1 轮 · 连续放大：全部旧底图 v1',
        kind: 'zoom-in',
        orderKind: 'row-major',
        requests: withVersion(base, allV1),
      },
      {
        name: '第 2 轮 · 横移后：8 个坐标出现新底图 v2',
        kind: 'pan',
        orderKind: 'row-major',
        requests: withVersion(base, middleVersion),
      },
      {
        name: '第 3 轮 · 缩回：全部回到旧底图 v1',
        kind: 'zoom-out',
        orderKind: 'row-major',
        requests: withVersion(base, allV1),
      },
    ],
    /** 题面给定/可推导的核验数字（用于测试与 UI 对照）。 */
    reference: {
      visits: 3 * cols * rows, // 96
      distinctPairs: cols * rows + switched.size, // 32 + 8 = 40
      budgetBytes: (cols * rows + switched.size) * TILE_BYTE_LENGTH, // 2560
      versionedBytes: (cols * rows + switched.size) * TILE_BYTE_LENGTH, // 2560
      coordinateOnlyBytes: (cols * rows + 2 * switched.size) * TILE_BYTE_LENGTH, // (32+16)*64=3072
      noCacheBytes: 3 * cols * rows * TILE_BYTE_LENGTH, // 96*64=6144
      coordinateOnlyFetches: cols * rows + 2 * switched.size, // 48
      versionedFetches: cols * rows + switched.size, // 40
    },
  };
}

function buildSample45Panned() {
  const cols = 9;
  const rows = 5;
  const switched = new Set();
  // 中间轮换版本区域：x=3..6、y=1..3 的 4×3 连续块，共 12 块（约 1/4）。
  for (let y = 1; y <= 3; y += 1) {
    for (let x = 3; x <= 6; x += 1) switched.add(`${x},${y}`);
  }
  const middleVersion = (c) => (switched.has(`${c.x},${c.y}`) ? 2 : 1);

  const r1Order = pannedScanOrder(cols, rows, 0, { snake: false });
  const r2Order = pannedScanOrder(cols, rows, 4, { snake: true });
  const r3Order = pannedScanOrder(cols, rows, 1, { snake: true });

  return {
    id: 'tiles-45-pan',
    title: '样本二：45 块 · 平移访问顺序 · 中间轮 12 块换版本',
    cols,
    rows,
    tileByteLength: TILE_BYTE_LENGTH,
    switchCount: switched.size,
    switchCoords: [...switched].map((s) => {
      const [x, y] = s.split(',').map(Number);
      return { x, y };
    }),
    rounds: [
      {
        name: '第 1 轮 · 放大：平移起点 panX=0（行优先扫描）',
        kind: 'zoom-in',
        orderKind: 'panned-pan0',
        requests: withVersion(r1Order, () => 1),
      },
      {
        name: '第 2 轮 · 横移：panX=4 旋转扫描 + 蛇形，12 块为 v2',
        kind: 'pan',
        orderKind: 'panned-pan4-snake',
        requests: withVersion(r2Order, middleVersion),
      },
      {
        name: '第 3 轮 · 缩回：panX=1 蛇形扫描，全部回到 v1',
        kind: 'zoom-out',
        orderKind: 'panned-pan1-snake',
        requests: withVersion(r3Order, () => 1),
      },
    ],
    reference: {
      visits: 3 * cols * rows, // 135
      distinctPairs: cols * rows + switched.size, // 45 + 12 = 57
      budgetBytes: (cols * rows + switched.size) * TILE_BYTE_LENGTH, // 3648
      versionedBytes: (cols * rows + switched.size) * TILE_BYTE_LENGTH,
      coordinateOnlyBytes: (cols * rows + 2 * switched.size) * TILE_BYTE_LENGTH, // (45+24)*64=4416
      noCacheBytes: 3 * cols * rows * TILE_BYTE_LENGTH, // 135*64=8640
      coordinateOnlyFetches: cols * rows + 2 * switched.size, // 69
      versionedFetches: cols * rows + switched.size, // 57
    },
  };
}

export const SCENARIOS = [buildSample32(), buildSample45Panned()];

export function getScenario(id) {
  const scenario = SCENARIOS.find((s) => s.id === id);
  if (!scenario) throw new Error(`未知场景：${id}，可选 ${SCENARIOS.map((s) => s.id).join(', ')}`);
  return scenario;
}

/** 统计整个过程中“不重复的 (坐标, 版本)”数量与总字节数（题面规定的取回上限）。 */
export function computeBudget(scenario) {
  const keys = new Set();
  for (const round of scenario.rounds) {
    for (const req of round.requests) {
      keys.add(tileKey(req.coord, req.version));
    }
  }
  const pairCount = keys.size;
  return {
    pairCount,
    byteLength: pairCount * scenario.tileByteLength,
    keys: [...keys],
  };
}

/** 把三轮请求展平为带轮次信息的步骤序列。 */
export function flattenRequests(scenario) {
  const steps = [];
  scenario.rounds.forEach((round, roundIndex) => {
    round.requests.forEach((req, stepInRound) => {
      steps.push({
        roundIndex,
        roundName: round.name,
        stepInRound,
        coord: req.coord,
        version: req.version,
      });
    });
  });
  return steps;
}
