// src/orientation.js
// 镜头朝向：横竖方向 + 镜像。所有变换都是纯函数，且可逆，
// 保证“屏幕上的每个像素”都能映射回本帧原生坐标，从而取到本帧自己的 Y/U/V。

export const ORIENTATIONS = [
  'landscape',        // 横屏，无镜像
  'landscape-mirror', // 横屏，水平镜像
  'portrait',         // 竖屏（画面顺时针旋转 90°）
  'portrait-mirror',  // 竖屏 + 镜像（逆时针 90°）
];

export function isPortrait(orientation) {
  return orientation === 'portrait' || orientation === 'portrait-mirror';
}

/**
 * 原生帧坐标 -> 视图（屏幕裁剪窗口）坐标。
 *
 * 视图本身是 36x24（横屏）或 24x36（竖屏），其在原生帧上的窗口由
 * viewOriginX/Y 给出；本函数只做朝向变换，窗口偏移由调用方叠加。
 *
 * @param {{x:number,y:number}} p 原生帧坐标
 * @param {string} orientation
 * @param {number} viewW 视图宽（朝向变换后的短边方向逻辑尺寸）
 * @param {number} viewH 视图高
 * @returns {{x:number,y:number}}
 */
export function sourceToView(p, orientation, viewW, viewH) {
  const { x, y } = p;
  switch (orientation) {
    case 'landscape':
      return { x, y };
    case 'landscape-mirror':
      return { x: viewW - 1 - x, y };
    case 'portrait':
      // 顺时针 90°：原生 (x,y) -> 视图 (viewW-1-y, x)
      return { x: viewW - 1 - y, y: x };
    case 'portrait-mirror':
      // 逆时针 90°（顺时针 90° 后再水平镜像）：(x,y) -> (y, viewH-1-x)
      return { x: y, y: viewH - 1 - x };
    default:
      throw new Error(`未知朝向: ${orientation}`);
  }
}

/**
 * 视图坐标 -> 原生帧坐标（sourceToView 的逆映射）。
 * 渲染每个屏幕像素时走这条路径去原生帧取数，确保像素与本帧原始数据一一对应。
 */
export function viewToSource(p, orientation, viewW, viewH) {
  const { x, y } = p;
  switch (orientation) {
    case 'landscape':
      return { x, y };
    case 'landscape-mirror':
      return { x: viewW - 1 - x, y };
    case 'portrait':
      // view (x,y) = (viewW-1-sy, sx) => sx=y, sy=viewW-1-x
      return { x: y, y: viewW - 1 - x };
    case 'portrait-mirror':
      // view (x,y) = (sy, viewH-1-sx) => sx=viewH-1-y, sy=x
      return { x: viewH - 1 - y, y: x };
    default:
      throw new Error(`未知朝向: ${orientation}`);
  }
}

/**
 * 把“视图坐标系下的矩形”映射为“原生帧坐标系下的矩形”。
 * 旋转会交换宽高；再与 viewOrigin 叠加并裁剪到帧边界。
 * 返回的矩形始终是规整的轴对齐矩形（minX/minY/width/height），
 * 可能因触碰帧边缘而被裁剪，width/height 可以为 0（完全落在帧外）。
 *
 * @param {{x:number,y:number,width:number,height:number}} viewRect
 * @param {string} orientation
 * @param {{x:number,y:number}} viewOrigin 视图左上角在原生帧中的位置
 * @param {number} frameW
 * @param {number} frameH
 */
export function mapViewRectToSource(viewRect, orientation, viewOrigin, frameW, frameH) {
  const viewW = isPortrait(orientation) ? 24 : 36;
  const viewH = isPortrait(orientation) ? 36 : 24;

  // 收集矩形四角映射后的原生坐标（相对视图）
  const corners = [
    { x: viewRect.x, y: viewRect.y },
    { x: viewRect.x + viewRect.width - 1, y: viewRect.y },
    { x: viewRect.x, y: viewRect.y + viewRect.height - 1 },
    { x: viewRect.x + viewRect.width - 1, y: viewRect.y + viewRect.height - 1 },
  ].map((p) => viewToSource(p, orientation, viewW, viewH));

  let minX = Math.min(...corners.map((p) => p.x));
  let maxX = Math.max(...corners.map((p) => p.x));
  let minY = Math.min(...corners.map((p) => p.y));
  let maxY = Math.max(...corners.map((p) => p.y));

  // 叠加视图在原生帧中的偏移
  minX += viewOrigin.x;
  maxX += viewOrigin.x;
  minY += viewOrigin.y;
  maxY += viewOrigin.y;

  // 裁剪到帧边界（边界条件：选框可以贴着甚至跨过帧边缘）
  const clipMinX = Math.max(minX, 0);
  const clipMinY = Math.max(minY, 0);
  const clipMaxX = Math.min(maxX, frameW - 1);
  const clipMaxY = Math.min(maxY, frameH - 1);

  if (clipMaxX < clipMinX || clipMaxY < clipMinY) {
    return { x: 0, y: 0, width: 0, height: 0, clipped: true };
  }
  const clipped = clipMinX !== minX || clipMinY !== minY || clipMaxX !== maxX || clipMaxY !== maxY;
  return {
    x: clipMinX,
    y: clipMinY,
    width: clipMaxX - clipMinX + 1,
    height: clipMaxY - clipMinY + 1,
    clipped,
  };
}
