/**
 * 合成展签数据（纯模块）。
 * 全部为程序生成的虚构展品信息，不包含任何真实机构 / 人物 / 凭据。
 * 题面要求一次访问中展签数量在 24..37 之间；默认 30，测试覆盖 24 与 37 边界。
 */

export const MIN_LABEL_COUNT = 24;
export const MAX_LABEL_COUNT = 37;
export const DEFAULT_LABEL_COUNT = 30;

/** 确定性 LCG，保证同一 count / seed 下生成的文字逐次一致（测试可比对）。 */
function mulberry32(seed) {
  let a = seed >>> 0;
  return function next() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const ARTIFACT_NOUNS = [
  '青铜礼器', '青瓷盏', '织锦残片', '石刻造像', '竹简册', '彩绘陶俑',
  '玉组佩', '黑漆耳杯', '白瓷枕', '铜奔马模型', '绢本山水', '活字印版',
  '琉璃珠串', '铁犁模型', '航海罗盘', '天文图碑', '编钟组件', '茶碾',
  '香薰炉', '砚台', '墨锭', '古琴', '琵琶', '棋局', '铠甲片', '瓦当',
  '画像砖', '银香囊', '鸡冠壶', '交钞版', '浑仪模型', '水车模型',
  '丝绸样本', '铜镜', '瓷瓶', '漆器盒', '骨笛', '陶罐',
];

const ORIGINS = [
  '合成馆藏 A 区', '合成馆藏 B 区', '虚拟展厅 01', '虚拟展厅 02',
  '数字库房 K-03', '数字库房 K-07', '临展「流光」', '临展「回响」',
];

const MATERIALS = [
  '青铜', '青瓷', '丝织', '石刻', '竹木', '陶土', '玉石', '髹漆', '银铜合金', '琉璃',
];

/**
 * 生成 count 张展签模型。
 * @param {number} count 24..37（越界会被 clamp）
 * @param {number} seed 合成种子
 * @returns {Array<{id:string, code:string, title:string, desc:string, origin:string}>}
 */
export function createLabelCatalog(count = DEFAULT_LABEL_COUNT, seed = 20261209) {
  const n = clampCount(count);
  const rand = mulberry32(seed);
  const usedTitles = new Set();
  const catalog = [];

  for (let i = 0; i < n; i += 1) {
    const seq = i + 1;
    const id = `EL-${String(seq).padStart(3, '0')}`;
    const code = `SYN-${String(seq).padStart(3, '0')}`;

    // 组合出稳定且互不相同的标题；若随机碰撞则追加序号。
    let noun = ARTIFACT_NOUNS[Math.floor(rand() * ARTIFACT_NOUNS.length)];
    let material = MATERIALS[Math.floor(rand() * MATERIALS.length)];
    let title = `${material}${noun}·${String(seq).padStart(2, '0')}`;
    let guard = 0;
    while (usedTitles.has(title) && guard < 50) {
      title = `${material}${noun}·${String(seq).padStart(2, '0')}-${guard + 1}`;
      guard += 1;
    }
    usedTitles.add(title);

    const origin = ORIGINS[Math.floor(rand() * ORIGINS.length)];
    const desc = `这是编号 ${code} 的合成展签，用于同源双窗换位与主题换色核验；`
      + `归属${origin}，文字内容随展签 Shadow Root 在两份文档间整体移动。`;

    catalog.push(Object.freeze({ id, code, title, desc, origin }));
  }

  return Object.freeze(catalog);
}

export function clampCount(count) {
  const n = Number.parseInt(count, 10);
  if (!Number.isFinite(n)) return DEFAULT_LABEL_COUNT;
  return Math.min(MAX_LABEL_COUNT, Math.max(MIN_LABEL_COUNT, n));
}

export function parseCountFromLocation(search = globalThis.location?.search ?? '') {
  const params = new URLSearchParams(search);
  const raw = params.get('count');
  if (raw === null) return DEFAULT_LABEL_COUNT;
  return clampCount(raw);
}
