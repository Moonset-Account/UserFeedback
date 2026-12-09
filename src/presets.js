// src/presets.js
// 题面中的两组朝向与坐标，以及边界条件测试场景。
// 所有矩形先在“视图坐标系”给出，再经 mapViewRectToSource 映射到原生帧。

export const VIEW_SIZE = { landscape: { w: 36, h: 24 }, portrait: { w: 24, h: 36 } };

// 默认视图窗口在 64x48 原生帧中的左上角（让 36x24 / 24x36 完整落在帧内）
export const DEFAULT_ORIGIN = {
  landscape: { x: 14, y: 12 }, // 覆盖 x:14..49, y:12..35
  portrait: { x: 20, y: 6 },   // 覆盖 x:20..43, y:6..41
};

/**
 * 组 α（252B 预算）：两个相邻选框在 6x4 像素区域重叠，第三个在对角。
 * 重叠导致 Y 去重 24B + 色度去重 12B = 36B，288 - 36 = 252。
 */
export const GROUP_ALPHA = {
  id: 'alpha',
  label: '组 α：横屏 + 镜像，选框相邻重叠（预算 252B/帧）',
  frameA: { orientation: 'landscape', viewOrigin: { ...DEFAULT_ORIGIN.landscape } },
  frameB: { orientation: 'landscape-mirror', viewOrigin: { ...DEFAULT_ORIGIN.landscape } },
  // 视图坐标（横屏 36x24）
  boxes: [
    { id: 'a1', x: 4, y: 4, width: 8, height: 8 },   // 选框 1
    { id: 'a2', x: 10, y: 8, width: 8, height: 8 },  // 选框 2：与框 1 在 x:10..15, y:8..11 重叠（6x4）
    { id: 'a3', x: 22, y: 14, width: 8, height: 8 }, // 选框 3：对角位置，与前两者不相交
  ],
  budgetPerFrame: 252,
};

/**
 * 组 β（288B 预算）：换到竖屏朝向与另一组坐标，三个选框互不相交，
 * 每个 8x8 选框 96B（Y 64 + UV 32），3 x 96 = 288。
 */
export const GROUP_BETA = {
  id: 'beta',
  label: '组 β：竖屏 + 竖屏镜像，选框互不相交（预算 288B/帧）',
  frameA: { orientation: 'portrait', viewOrigin: { ...DEFAULT_ORIGIN.portrait } },
  frameB: { orientation: 'portrait-mirror', viewOrigin: { ...DEFAULT_ORIGIN.portrait } },
  // 视图坐标（竖屏 24x36）
  boxes: [
    { id: 'b1', x: 2, y: 2, width: 8, height: 8 },
    { id: 'b2', x: 14, y: 2, width: 8, height: 8 },  // x:14..21 与框1 x:2..9 间隔 4 像素
    { id: 'b3', x: 8, y: 20, width: 8, height: 8 },  // 对角方向
  ],
  budgetPerFrame: 288,
};

export const GROUPS = [GROUP_ALPHA, GROUP_BETA];

/**
 * 边界条件场景（供测试与页面手动验证）：
 * - odd-origin 选框起点为奇数，必然跨越色度块垂直边界；
 * - frame-edge 选框映射后越过原生帧边缘，需要裁剪且不能借用帧外/邻帧数据；
 * - zero-area 选框完全落在帧外，复制量必须为 0。
 */
export const EDGE_PRESETS = {
  oddOrigin: {
    id: 'odd-origin',
    label: '奇数起点：跨越色度块边界',
    orientation: 'landscape',
    viewOrigin: { ...DEFAULT_ORIGIN.landscape },
    boxes: [
      { id: 'o1', x: 5, y: 7, width: 7, height: 6 }, // 原生 x:19（奇）, y:19（奇）
    ],
  },
  frameEdge: {
    id: 'frame-edge',
    label: '帧边缘：选框越界后裁剪',
    orientation: 'landscape',
    viewOrigin: { x: 58, y: 42 }, // 视图窗口大部分越出 64x48 帧
    boxes: [
      { id: 'e1', x: 0, y: 0, width: 8, height: 8 },   // 原生 (58,42)：裁剪到 6x6
      { id: 'e2', x: 30, y: 18, width: 8, height: 8 }, // 原生 (88,60)：完全在帧外
    ],
  },
  zeroArea: {
    id: 'zero-area',
    label: '零面积：选框完全落在帧外',
    orientation: 'landscape',
    viewOrigin: { x: 58, y: 42 },
    boxes: [
      { id: 'z1', x: 10, y: 10, width: 8, height: 8 }, // 原生 (68,52)：完全在帧外，复制量必须为 0
    ],
  },
};
