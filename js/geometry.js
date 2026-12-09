/**
 * geometry.js —— 在真实 DOM 上核验整数像素铺满与边线方向。
 *
 * 核验发生在“写批次结束之后”的只读阶段（不是换宽批次内部），
 * 因此这些 getBoundingClientRect 读取不会计入换宽批次的布局预算。
 */

import { physicalColumns } from './ruler-layout.js';

const EPS = 0.02; // CSS px 容差：兼容浏览器缩放等非默认状态；默认 100% 缩放为精确相等

function approx(a, b) {
  return Math.abs(a - b) <= EPS;
}

/**
 * 核验单个标尺 DOM。
 * @param {HTMLElement} ruler 带 data-columns / data-dir / 内联 width 的 .ruler
 */
export function verifyRuler(ruler) {
  const failures = [];
  const totalFromStyle = Number.parseFloat(ruler.style.width);
  const columns = Number(ruler.dataset.columns);
  const dir = ruler.dataset.dir;

  if (!Number.isInteger(totalFromStyle) || totalFromStyle < 0) {
    failures.push(`标尺内联宽度不是非负整数：${ruler.style.width}`);
  }
  if (!Number.isInteger(columns) || columns <= 0) {
    failures.push(`data-columns 非法：${ruler.dataset.columns}`);
  }
  if (dir !== 'ltr' && dir !== 'rtl') {
    failures.push(`data-dir 非法：${ruler.dataset.dir}`);
  }

  const model = physicalColumns(totalFromStyle, columns, dir);
  const rulerRect = ruler.getBoundingClientRect();
  const colEls = Array.from(ruler.querySelectorAll(':scope > .ruler-col'));

  if (colEls.length !== columns) {
    failures.push(`DOM 列数 ${colEls.length} != 模型列数 ${columns}`);
  }
  if (!approx(rulerRect.width, totalFromStyle)) {
    failures.push(`标尺盒宽 ${rulerRect.width} 与设定宽度 ${totalFromStyle} 不符`);
  }

  let rectSum = 0;
  colEls.forEach((colEl, k) => {
    const pc = model[k];
    if (!pc) return;
    const colRect = colEl.getBoundingClientRect();
    const edge = colEl.querySelector(':scope > .col-edge');
    if (!edge) {
      failures.push(`第 ${k} 列缺少 .col-edge 边线元素`);
      return;
    }
    const edgeRect = edge.getBoundingClientRect();
    const leftOffset = colRect.left - rulerRect.left;

    rectSum += colRect.width;

    // 1) 列宽必须等于整数分配值（不得出现半像素分配）。
    if (colEl.style.width !== `${pc.width}px`) {
      failures.push(`第 ${k} 列内联宽度 ${colEl.style.width} != ${pc.width}px`);
    }
    if (!approx(colRect.width, pc.width)) {
      failures.push(`第 ${k} 列渲染宽 ${colRect.width} != 整数分配 ${pc.width}`);
    }
    // 2) 列盒物理左缘必须落在模型坐标（拼接无缝）。
    if (!approx(leftOffset, pc.physicalLeft)) {
      failures.push(
        `第 ${k} 列物理左缘 ${leftOffset.toFixed(3)} != 模型 ${pc.physicalLeft}（${dir}）`,
      );
    }
    // 3) 边线必须是 1px，且贴在该列的“阅读起点一侧”。
    if (!approx(edgeRect.width, 1)) {
      failures.push(`第 ${k} 列边线宽 ${edgeRect.width} 不是 1px`);
    }
    if (dir === 'ltr') {
      if (!approx(edgeRect.left, colRect.left)) {
        failures.push(`LTR 第 ${k} 列边线未贴左起侧：edge.left=${edgeRect.left} col.left=${colRect.left}`);
      }
    } else {
      if (!approx(edgeRect.right, colRect.right)) {
        failures.push(`RTL 第 ${k} 列边线未贴右起侧：edge.right=${edgeRect.right} col.right=${colRect.right}`);
      }
    }
  });

  // 4) 所有刻度铺满实际宽度：列盒宽度之和 === 标尺实际宽度。
  if (!approx(rectSum, totalFromStyle)) {
    failures.push(`列宽之和 ${rectSum.toFixed(3)} != 标尺实际宽度 ${totalFromStyle}`);
  }

  return {
    ok: failures.length === 0,
    id: ruler.dataset.id ?? null,
    dir,
    columns,
    total: totalFromStyle,
    failures,
    model,
  };
}

/** 核验整个制作台的全部行视图。 */
export function verifyStudio(studio) {
  const reports = studio.rowViews.map((view) => verifyRuler(view.ruler));
  const failures = reports.flatMap((r) => r.failures.map((f) => `[${r.id ?? 'ruler'}] ${f}`));
  return {
    ok: reports.every((r) => r.ok),
    rowCount: reports.length,
    passedRows: reports.filter((r) => r.ok).length,
    failures,
    reports,
  };
}

/** 等待两帧，让浏览器完成批次后的首次渲染。 */
export function nextFrames(count = 2) {
  return new Promise((resolve) => {
    let remaining = count;
    const tick = () => {
      remaining -= 1;
      if (remaining <= 0) resolve();
      else requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  });
}
