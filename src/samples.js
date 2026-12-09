// 全部为本地合成输入，不含任何真实数据。
// 字素构成刻意覆盖：汉字、带组合重音的 e（e + U+0301 等）、
// 国旗（regional indicator 对）、ZWJ 家庭 emoji、肤色修饰、键位帽、零宽连接序列。

import { segmentGraphemes } from './grapheme.js';

// 可复现的伪随机（mulberry32），用于生成“更换混排顺序”的确定性变体。
export function mulberry32(seed) {
  let a = seed >>> 0;
  return function rand() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function shuffled(arr, seed) {
  const out = arr.slice();
  const rand = mulberry32(seed);
  for (let i = out.length - 1; i > 0; i -= 1) {
    const j = Math.floor(rand() * (i + 1));
    [out[i], out[j]] = [out[j], out[i]];
  }
  return out;
}

// 37 个字素簇
export const SAMPLE_37 = [
  '白', '腹', '蓝', '尾', '鸲', // 5 汉字
  'é', 'è', 'ê', 'ë', // 4 组合重音 e
  '🇨🇳', '🇯🇵', '🇫🇷', '🇧🇷', // 4 国旗
  '👨‍👩‍👧‍👦', // 1 ZWJ 家庭
  '👋🏽', '👍🏻', '🦻🏿', // 3 带肤色修饰
  '7️⃣', '*️⃣', '#️⃣', // 3 键位帽
  '🏳️‍🌈', // 1 彩虹旗 ZWJ
  '🧑‍🔬', // 1 科学家 ZWJ
  'A', 'b', '0', '7', '-', '_', '/', // 7 ASCII
  'å', 'ß', 'œ', 'ŵ', // 4 拉丁
  '？', '～', // 2 全角标点
].reduce((acc, x) => acc.concat(segmentGraphemes(x)), []);

// 24 个字素簇
export const SAMPLE_24 = [
  '朱', '雀', '标', '本', // 4 汉字
  'é', 'ě', // 2 组合重音 e
  '🇺🇳', '🇰🇷', // 2 国旗
  '👩‍👩‍👦', // 1 ZWJ 家庭
  '👏🏼', '🙏🏾', // 2 肤色修饰
  '9️⃣', // 1 键位帽
  '🧑‍🎨', // 1 艺术家 ZWJ
  'Q', 'x', '3', '/', // 4 ASCII
  'é', 'ñ', 'ü', // 3 预组字符
  '、', '。', // 2 CJK 标点
  '🪶', '🔬', // 2 普通 emoji
].reduce((acc, x) => acc.concat(segmentGraphemes(x)), []);

export const SAMPLES = [
  { name: 'sample-37', clusters: SAMPLE_37 },
  { name: 'sample-24', clusters: SAMPLE_24 },
];

// 每个样本再给 3 个确定性乱序变体，用于“更换混排顺序”的等价性验证。
export function allSampleVariants() {
  const variants = [];
  for (const s of SAMPLES) {
    variants.push({ name: s.name, clusters: s.clusters, seed: null });
    for (const seed of [101, 202, 303]) {
      variants.push({
        name: `${s.name}-shuffle-${seed}`,
        clusters: shuffled(s.clusters, seed),
        seed,
      });
    }
  }
  return variants;
}
