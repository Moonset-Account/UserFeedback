// 预览窗口几何（纯函数，浏览器与 Node 测试共用同一份）。
//
// 模型：八张纹理在循环条带上按槽位 0..7 排列，每槽 128px。
// 预览窗后备宽度 = 2 槽 = 256px，静止时显示窗口起点 pos 的 [pos, pos+1]。
// 每次移动只走一个槽位（步长 1），所以相邻窗口恰好共享一张：
//   窗口 pos   = { pos,   pos+1 }
//   窗口 pos+1 = { pos+1, pos+2 }  -> 共享 pos+1。
// 环绕时按模 8 取纹理，例如 pos=7 的窗口是 {7,0}，下一步是 {0,1}，共享 0。

import { TEXTURE_SIZE, TEXTURE_COUNT, PREVIEW_WIDTH } from './config.js';

export const mod = (n, m) => ((n % m) + m) % m;

export const NEXT = 1;
export const PREV = -1;

// 静止窗口露出的两个纹理编号（环绕取模）。
export function windowSlots(pos, count = TEXTURE_COUNT) {
  const p = mod(pos, count);
  return [p, mod(p + 1, count)];
}

// 一步之后的窗口起点。动作 +1 向后（下一张方向），-1 向前（回退方向）。
export function nextPos(pos, dir, count = TEXTURE_COUNT) {
  return mod(pos + dir, count);
}

// 相邻两个静止窗口共享的纹理编号。
export function sharedTexture(pos, dir, count = TEXTURE_COUNT) {
  const p = mod(pos, count);
  return dir > 0 ? mod(p + 1, count) : p;
}

// 一次移动过渡中，条带上参与绘制的三个“未取模槽位”。
// 正向：[from, from+1, from+2]（退出者 / 共享者 / 进入者）
// 反向：[from-1, from, from+1]（进入者 / 共享者 / 退出者）
// 返回的 layoutIndex 用于像素坐标计算（允许为 -1 或 8，表示环绕另一侧），
// textureId 是真正取纹理用的循环编号。
export function stepNeighborhood(from, dir, count = TEXTURE_COUNT) {
  const ints = dir > 0 ? [from, from + 1, from + 2] : [from - 1, from, from + 1];
  return ints.map((layoutIndex, order) => ({
    layoutIndex,
    textureId: mod(layoutIndex, count),
    role:
      order === 1
        ? 'shared' // 相邻窗口共享、全程可见的那张
        : dir > 0
          ? order === 0
            ? 'exiting'
            : 'entering'
          : order === 0
            ? 'entering'
            : 'exiting',
  }));
}

// 进度 p∈[0,1] 时，layoutIndex=i 的纹理左上角在预览画布上的 x 坐标。
// 等效窗口起点在条带坐标中为 from + dir*p。
export function textureCanvasX(layoutIndex, from, dir, p, size = TEXTURE_SIZE) {
  return size * (layoutIndex - (from + dir * p));
}

// 某过渡帧中与预览矩形 [0, PREVIEW_WIDTH] 有正面积交集的纹理编号集合。
// 颜色解码器的结果不允许出现在这个集合之外（防“已退出纹理仍被计数”）。
export function frameVisibleIds(from, dir, p, count = TEXTURE_COUNT) {
  const visible = new Set();
  for (const slot of stepNeighborhood(from, dir, count)) {
    const x = textureCanvasX(slot.layoutIndex, from, dir, p);
    if (x < PREVIEW_WIDTH && x + TEXTURE_SIZE > 0) {
      visible.add(slot.textureId);
    }
  }
  return [...visible].sort((a, b) => a - b);
}

// 判断给定 x 位置的 128 宽纹理是否完全在画布外（渲染跳过用）。
export function isTextureOffscreen(x, width = PREVIEW_WIDTH, size = TEXTURE_SIZE) {
  return x + size <= 0 || x >= width;
}
