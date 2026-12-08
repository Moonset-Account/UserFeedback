// 全局规格常量 —— 严格对应题面中的尺寸、数量与面积上限。
// 题面：产品说明图由八张 128×128 的 RGBA 纹理拼成；预览窗口每次只显示两张；
// 移动时相邻窗口共享一张；正确口径下峰值活动解码面积不得超过三张纹理。

export const TEXTURE_SIZE = 128; // 每张纹理边长（像素）
export const TEXTURE_COUNT = 8; // 纹理张数
export const TEXTURE_AREA = TEXTURE_SIZE * TEXTURE_SIZE; // 单张面积 = 16384 px²

export const WINDOW_SIZE = 2; // 预览窗口每次露出的纹理张数
export const SHARED_ON_MOVE = 1; // 相邻窗口共享的纹理张数（步长 = 1 个纹理槽位）

// 题面给出的硬上限：已经退出窗口的纹理（在退出当步的过渡帧中仍可能被实际采到）
// 不得使峰值活动解码面积超过三张。
export const PEAK_LIMIT_TEXTURES = 3;
export const PEAK_LIMIT_AREA = PEAK_LIMIT_TEXTURES * TEXTURE_AREA; // 49152 px²

// 预览画布后备分辨率：恰好并排放下两张 128×128 纹理。
// CSS 可以放大显示，但 getImageData 读到的是这块真实后备像素。
export const PREVIEW_WIDTH = WINDOW_SIZE * TEXTURE_SIZE; // 256
export const PREVIEW_HEIGHT = TEXTURE_SIZE; // 128
export const PREVIEW_PIXELS = PREVIEW_WIDTH * PREVIEW_HEIGHT; // 32768 = 2 张

// 每个移动步采样的过渡帧数。取 9 帧 => 进度 p = k/8，
// 128*p 永远是 16px 的整数倍，所有 drawImage 都是整数对齐、1:1 像素拷贝，
// 不会引入亚像素滤波混色，颜色核验因此是确定性的“实际颜色”检查。
export const SAMPLES_PER_STEP = 9;

// 颜色解码：RGB 欧氏距离阈值（0..~441）。调色板家族之间最小间距远大于此，
// 而同族明暗变体与混合色都落在家族签名附近。
export const MATCH_THRESHOLD = 88;

// 面积判定容差（像素）：覆盖分类器在抗锯齿/混合边缘上的少量边界误差。
export const AREA_EPSILON_PX = 256; // 约 1.56% 张

// 几何外颜色证据预算：单个回放步的全部采样帧中，被解码到“该帧几何不可见
// 纹理”的像素总数上限。合成调色板间距充足，正常解码应接近 0；而真正的
// “已退出纹理仍被累计”缺陷会在任一帧产生数千~上万像素的外溢，必然超限。
export const FOREIGN_PIXEL_BUDGET_PER_STEP = 512;

// 预览窗不被纹理覆盖处的底色（深色工作台背景），与八个纹理家族颜色都远离。
export const PREVIEW_BACKDROP = Object.freeze([14, 17, 26, 255]);

// 性能预算（毫秒）：45 步 × 9 帧的真实 Canvas 颜色解码必须在此之内完成。
// 取宽松上限，避免低速机器上的偶发抖动造成假失败；真实耗时会原样记录。
export const PERF_BUDGET_MS_45 = 8000;

// 八个合成纹理的基色（sRGB RGB）。刻意拉开色相与 RGB 距离，
// 保证“按实际颜色”可以把像素稳定回解到唯一纹理槽位。
export const PALETTE_BASE = Object.freeze([
  [224, 52, 64], // 0 朱红
  [240, 138, 36], // 1 橙
  [214, 196, 40], // 2 黄
  [46, 178, 92], // 3 绿
  [32, 178, 196], // 4 青
  [58, 96, 224], // 5 蓝
  [150, 64, 214], // 6 紫
  [224, 58, 178], // 7 品红
]);

export function rgbaString([r, g, b], a = 1) {
  return `rgba(${r | 0},${g | 0},${b | 0},${a})`;
}

export function mixRgb(a, b, t) {
  return [
    Math.round(a[0] + (b[0] - a[0]) * t),
    Math.round(a[1] + (b[1] - a[1]) * t),
    Math.round(a[2] + (b[2] - a[2]) * t),
  ];
}
