/**
 * samples.js —— 全部为确定性合成输入（无任何外部数据、无凭据、无网络）。
 *
 * 37 行样本覆盖题面全部组合：
 *  - 列数：5 或 7（i % 3 === 0 的行为 5 列，其余 7 列）；
 *  - 方向：ltr / rtl 交替混排（偶数下标左起，奇数下标右起）；
 *  - 侧栏：i % 5 === 2 的行被侧栏多占 5px，标尺实际宽度 = 切换宽度 - 5。
 */

export const SIDEBAR_PX = 5;
export const SAMPLE_ROW_COUNT = 37;

/** 制作台一次切换的两个宽度档位（整数 px，均为单一数据源）。 */
export const WIDTH_PRESETS = Object.freeze([
  Object.freeze({ id: 'standard', label: '标准宽度', width: 960 }),
  Object.freeze({ id: 'wide', label: '宽幅切换', width: 1180 }),
]);

export const BASE_WIDTH = WIDTH_PRESETS[0].width;
export const SWITCH_WIDTH = WIDTH_PRESETS[1].width;

/** 确定性 LCG 伪随机数（仅用于让样本属性分布自然，结果可复现）。 */
function makeRng(seed) {
  let state = seed >>> 0;
  return () => {
    state = (state * 1664525 + 1013904223) >>> 0;
    return state / 4294967296;
  };
}

function buildSampleRows() {
  const rows = [];
  for (let i = 0; i < SAMPLE_ROW_COUNT; i += 1) {
    const rng = makeRng(20261209 + i * 7919);
    // 消耗一次随机数，保证每行“随机种子”字段真实存在且可复现。
    const seedValue = Math.floor(rng() * 1_000_000);

    rows.push({
      id: `R${String(i + 1).padStart(2, '0')}`,
      index: i,
      columns: i % 3 === 0 ? 5 : 7,
      dir: i % 2 === 0 ? 'ltr' : 'rtl',
      sidebar: i % 5 === 2 ? SIDEBAR_PX : 0,
      seed: seedValue,
    });
  }
  return Object.freeze(rows.map((r) => Object.freeze(r)));
}

export const SAMPLE_ROWS = buildSampleRows();

/**
 * 经典边界标本：题面点名的 127px / 7 列，以及相邻的 5 列对照。
 * 这些标本在制作台顶部“校准区”以真实 DOM 并排渲染，供肉眼与测试核验。
 */
export const CANONICAL_CASES = Object.freeze([
  Object.freeze({
    id: 'canon-127-7-ltr',
    total: 127,
    columns: 7,
    dir: 'ltr',
    title: '127px ÷ 7 列 · 左起',
    formula: '127 = 7×18 + 1 → 阅读起点列 19px，其余 6 列各 18px',
  }),
  Object.freeze({
    id: 'canon-127-7-rtl',
    total: 127,
    columns: 7,
    dir: 'rtl',
    title: '127px ÷ 7 列 · 右起',
    formula: '余数 1px 同样属于阅读起点：物理最右列 19px',
  }),
  Object.freeze({
    id: 'canon-127-5-ltr',
    total: 127,
    columns: 5,
    dir: 'ltr',
    title: '127px ÷ 5 列 · 左起（对照）',
    formula: '127 = 5×25 + 2 → 起点侧两列各 26px，其余各 25px',
  }),
]);

/** 供测试/审计使用的汇总统计（真实由数据派生）。 */
export function sampleStats(rows = SAMPLE_ROWS) {
  return {
    total: rows.length,
    columns5: rows.filter((r) => r.columns === 5).length,
    columns7: rows.filter((r) => r.columns === 7).length,
    ltr: rows.filter((r) => r.dir === 'ltr').length,
    rtl: rows.filter((r) => r.dir === 'rtl').length,
    sidebarRows: rows.filter((r) => r.sidebar > 0).length,
    sidebarPx: SIDEBAR_PX,
  };
}
