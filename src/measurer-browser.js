// 浏览器真实测宽：Canvas 2D 的 measureText 与同字体 DOM 渲染前进宽度一致。
// 字体固定为 16px 等宽字体栈（仅本地系统字体，不加载任何网络字体）。

export const FONT_STACK =
  '16px ui-monospace, "SF Mono", Menlo, Consolas, "Liberation Mono", monospace';

let ctx = null;

function getCtx() {
  if (ctx) return ctx;
  const canvas = document.createElement('canvas');
  ctx = canvas.getContext('2d');
  ctx.font = FONT_STACK;
  return ctx;
}

/**
 * 真实浏览器测宽。同一 ctx/font 下结果稳定，可重复调用。
 */
export function canvasMeasure(text) {
  return getCtx().measureText(text).width;
}

/**
 * 带探测计数的测宽包装（题目关心的“测了几次候选串”）。
 */
export function countedMeasure(measure = canvasMeasure) {
  const calls = [];
  const fn = (text) => {
    const width = measure(text);
    calls.push({ text, width });
    return width;
  };
  fn.calls = calls;
  fn.count = () => calls.length;
  return fn;
}
