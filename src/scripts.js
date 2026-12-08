// 题面要求计入核验的回放脚本（全部为显式、确定性、可逐字审阅的合成输入）：
//   - 32 步回放（主场景，题面缺陷在 32 步后显现为峰值八张）
//   - 回退（连续 -1，以及混合序列中的反向段）
//   - 环绕（越过 7<->0 接缝的正向/反向移动）
//   - 45 步回放（更长的混合序列）
//
// 脚本用“有意义的运动块”拼接，构造上保证：长度精确、两个方向都出现、
// 起点 pos=0 的轨迹遍历全部 8 个槽位、且多次穿过 7↔0 环绕接缝。

import { NEXT, PREV } from './geometry.js';

export const forwardScript = (n) => Array.from({ length: n }, () => NEXT);
export const backwardScript = (n) => Array.from({ length: n }, () => PREV);

// 32 步纯前进：循环条带上转 4 圈，三次越过 7->0 环绕接缝；
// 旧累计口径在前 8 步即可集齐八张，32 步后峰值保持八张（题面现象）。
export const SCRIPT_FORWARD_32 = forwardScript(32);

// 32 步连续回退：反向绕条带 4 圈，三次越过 0->7 环绕接缝。
export const SCRIPT_BACKWARD_32 = backwardScript(32);

// 环绕边界专用脚本（从 pos=0 出发，共 16 步）：
//   7 次前进到 pos=7（静止窗口 {7,0}，已是环绕窗口）；
//   1 次前进越过 7->0 接缝到 pos=0（过渡邻域 {7,0,1}）；
//   1 次回退越过 0->7 接缝回到 pos=7（过渡邻域 {7,0,1}）；
//   7 次回退回到 pos=0（终点与起点一致，便于重复回放）。
export const SCRIPT_WRAP_SEAM = [
  ...forwardScript(7),
  NEXT, // 7 -> 0（正向环绕）
  PREV, // 0 -> 7（反向环绕）
  ...backwardScript(7), // 7 -> 6 -> ... -> 0
]; // 长度 7 + 1 + 1 + 7 = 16

// 32 步确定性混合：
//   8 前进（完整遍历八槽并穿过一次 7->0）
// + 4 回退（穿过 0->7，到 pos=4）
// + 6 前进（到 pos=2，途中再穿 7->0）
// + 7 前进 + 7 回退（在 pos=2 附近往返，各穿一次接缝，回到 pos=2）
// 合计 8+4+6+7+7 = 32；正向 21 步、反向 11 步；覆盖全部 8 张。
export const SCRIPT_MIXED_32 = [
  ...forwardScript(8),
  ...backwardScript(4),
  ...forwardScript(6),
  ...forwardScript(7),
  ...backwardScript(7),
];

// 45 步确定性混合（题面明确要求同样计入）：
//   8 前进（完整一圈，覆盖八张）
// + 8 回退（完整反向一圈回到 0）
// + 12 前进（到 pos=4，穿过接缝一次）
// + 9 回退（到 pos=3，穿过 0->7 一次）
// + 4 前进 + 4 回退（pos=3 附近往返，到 pos=3）
// 合计 8+8+12+9+4+4 = 45；正向 24 步、反向 21 步；多次环绕跨越。
export const SCRIPT_MIXED_45 = [
  ...forwardScript(8),
  ...backwardScript(8),
  ...forwardScript(12),
  ...backwardScript(9),
  ...forwardScript(4),
  ...backwardScript(4),
];

export const SCRIPT_NAMES = {
  'forward-32': SCRIPT_FORWARD_32,
  'mixed-32': SCRIPT_MIXED_32,
  'backward-32': SCRIPT_BACKWARD_32,
  'wrap-seam': SCRIPT_WRAP_SEAM,
  'mixed-45': SCRIPT_MIXED_45,
};

export function describeScript(actions) {
  let nextCount = 0;
  let prevCount = 0;
  for (const a of actions) {
    if (a > 0) nextCount += 1;
    else prevCount += 1;
  }
  return { length: actions.length, nextCount, prevCount };
}
