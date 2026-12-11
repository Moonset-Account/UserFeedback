/**
 * 选版与内容尺寸的纯函数。
 *
 * 关键约束：版别只能按「最终外框宽度」判定，绝不能拿内容宽度反推。
 * 宽版的内容宽度可能小于 200（例如外框 216 → 内容 184），
 * 若用内容宽度选版就会在 216 → 184 → 选紧凑 → 200 → 选宽版 之间来回跳。
 */

export const TIER_THRESHOLD = 200;
export const PADDING_BY_TIER = Object.freeze({ compact: 8, wide: 16 });
export const TIERS = Object.freeze(['compact', 'wide']);

function toPx(value) {
  return Number.isFinite(value) ? Math.max(0, Math.round(value)) : 0;
}

/** 以 200px 为界：>= 200 为宽版，< 200 为紧凑版。 */
export function selectTier(outerWidth) {
  return toPx(outerWidth) >= TIER_THRESHOLD ? 'wide' : 'compact';
}

/**
 * 外框由宿主页决定，左右与上下两侧都各占一档内边距。
 * 返回内容盒的实际宽高（不会为负）。
 */
export function computeLayout(outerWidth, outerHeight) {
  const outerW = toPx(outerWidth);
  const outerH = toPx(outerHeight);
  const tier = selectTier(outerW);
  const padding = PADDING_BY_TIER[tier];
  return {
    outerW,
    outerH,
    tier,
    padding,
    contentW: Math.max(0, outerW - padding * 2),
    contentH: Math.max(0, outerH - padding * 2),
    signature: `${outerW}x${outerH}`,
  };
}

/** 回执自洽校验：回报的版别/内边距/内容尺寸必须与最终外框完全一致。 */
export function isConsistentReceipt(receipt) {
  if (!receipt || typeof receipt !== 'object') return false;
  const { outerW, outerH, tier, padding, contentW, contentH } = receipt;
  if (![outerW, outerH, padding, contentW, contentH].every(Number.isInteger)) {
    return false;
  }
  const layout = computeLayout(outerW, outerH);
  return (
    layout.tier === tier &&
    layout.padding === padding &&
    layout.contentW === contentW &&
    layout.contentH === contentH
  );
}
