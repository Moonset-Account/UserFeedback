// 颜色家族与解码签名表。
// 每张纹理拥有一个基色以及由它确定性派生的明/暗变体；
// 纹理内部所有图案颜色都来自这一家族（含 alpha 混合后的中间色），
// 因此按实际 RGB 颜色可以把像素回解到唯一的纹理编号。

import { PALETTE_BASE, mixRgb } from './config.js';

export const FAMILY_LABELS = ['红', '橙', '黄', '绿', '青', '蓝', '紫', '品红'];

// 每个纹理家族的四个签名色（解码器的查找键）。
export function buildFamilies() {
  return PALETTE_BASE.map((base, id) => {
    const tint = mixRgb(base, [255, 255, 255], 0.55); // 高光/亮条
    const light = mixRgb(base, [255, 255, 255], 0.82); // 核心亮点
    const shade = mixRgb(base, [0, 0, 0], 0.42); // 边框/暗纹
    return { id, label: FAMILY_LABELS[id], base, tint, light, shade };
  });
}

export const FAMILIES = buildFamilies();

// 展平成解码器使用的签名列表：{ id, r, g, b }。
export function buildSignatures(families = FAMILIES) {
  const sigs = [];
  for (const fam of families) {
    for (const color of [fam.base, fam.tint, fam.light, fam.shade]) {
      sigs.push({ id: fam.id, r: color[0], g: color[1], b: color[2] });
    }
  }
  return sigs;
}

export const SIGNATURES = buildSignatures();
