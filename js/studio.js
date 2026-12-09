/**
 * studio.js —— 制作台 DOM 渲染与换宽批处理。
 *
 * 关键性能契约：
 *  - 宽度只有一个真相来源：切换目标 width；每行标尺实际宽度 = width - row.sidebar
 *    （sidebar 仅取 0 或 5），列宽由纯函数 distributeWidths 一次算好；
 *  - applyWidthBatch 是纯写阶段：只写 style / textContent，不读取任何布局属性，
 *    因此 37 行 × 5/7 列的整批换宽不会产生任何强制同步布局；
 *  - 浏览器在帧末把整批写入合并为一次（或少数几次）原生布局。
 */

import { distributeWidths } from './ruler-layout.js';
import { SAMPLE_ROWS, BASE_WIDTH } from './samples.js';

/**
 * 创建一个标尺 DOM（列数、方向、总宽均由整数模型决定）。
 * @param {{totalWidth:number, columns:number, dir:'ltr'|'rtl', id?:string, compact?:boolean, highlightExtra?:boolean}} opts
 */
export function createRulerElement({ totalWidth, columns, dir, id = '', compact = false, highlightExtra = false }) {
  const ruler = document.createElement('div');
  ruler.className = `ruler${compact ? ' ruler--compact' : ''}`;
  ruler.setAttribute('dir', dir);
  ruler.dataset.dir = dir;
  ruler.dataset.columns = String(columns);
  if (id) ruler.dataset.id = id;
  ruler.style.width = `${totalWidth}px`;

  const widths = distributeWidths(totalWidth, columns, dir);
  const base = Math.floor(totalWidth / columns);
  const remainder = totalWidth - base * columns;

  widths.forEach((width, k) => {
    const col = document.createElement('div');
    col.className = 'ruler-col';
    col.style.width = `${width}px`;
    col.dataset.readingIndex = String(k);
    // 阅读起点侧的余数列（前 remainder 列）拿到 +1px。
    if (highlightExtra && k < remainder) col.classList.add('col--extra');

    const edge = document.createElement('span');
    edge.className = 'col-edge';
    edge.setAttribute('aria-hidden', 'true');

    const label = document.createElement('span');
    label.className = 'col-label';
    label.textContent = String(width);
    label.setAttribute('aria-hidden', 'true');

    col.append(edge, label);
    ruler.appendChild(col);
  });

  return ruler;
}

/**
 * 按整数模型刷新一个已存在标尺：标尺宽、每列整数宽、列内数字标签一次性写好。
 * 纯写阶段函数——不读取任何布局属性，可安全用于同批换宽。
 * @returns {number[]} 本次分配的阅读顺序宽度数组
 */
export function applyRulerWidth(ruler, totalWidth, columns, dir) {
  ruler.style.width = `${totalWidth}px`;
  const widths = distributeWidths(totalWidth, columns, dir);
  const colEls = ruler.querySelectorAll(':scope > .ruler-col');
  colEls.forEach((colEl, k) => {
    colEl.style.width = `${widths[k]}px`;
    const label = colEl.querySelector(':scope > .col-label');
    if (label) label.textContent = String(widths[k]);
  });
  return widths;
}

/** 创建一个样本行（头部元信息 + 标尺 + 可能存在的 5px 侧栏轨道）。 */
export function createSampleRow(row, width) {
  const article = document.createElement('article');
  article.className = 'sample-row';
  article.dataset.id = row.id;
  article.dataset.dir = row.dir;
  article.dataset.columns = String(row.columns);
  article.dataset.sidebar = String(row.sidebar);

  const dirText = row.dir === 'ltr' ? '左起 LTR' : '右起 RTL';
  const sideBadge = row.sidebar > 0
    ? `<span class="badge badge--side">侧栏多占 ${row.sidebar}px</span>`
    : '';

  const header = document.createElement('header');
  header.className = 'row-head';
  header.innerHTML = `
    <span class="row-id">${row.id}</span>
    <span class="badge">${row.columns} 列</span>
    <span class="badge badge--${row.dir}">${dirText}</span>
    ${sideBadge}
    <span class="row-width">标尺实际宽 <b data-role="ruler-width">0</b>px</span>
  `;

  const body = document.createElement('div');
  body.className = 'row-body';

  const rulerWidth = width - row.sidebar;
  const ruler = createRulerElement({
    totalWidth: rulerWidth,
    columns: row.columns,
    dir: row.dir,
    id: row.id,
    compact: true,
  });
  ruler.dataset.role = 'ruler';
  body.appendChild(ruler);

  if (row.sidebar > 0) {
    const rail = document.createElement('aside');
    rail.className = 'side-rail';
    rail.style.width = `${row.sidebar}px`;
    rail.title = `侧栏多占 ${row.sidebar} 像素`;
    rail.setAttribute('aria-label', `侧栏占用 ${row.sidebar} 像素`);
    body.appendChild(rail);
  }

  article.append(header, body);
  article.querySelector('[data-role="ruler-width"]').textContent = String(rulerWidth);

  return { article, ruler, row };
}

/**
 * 创建制作台实例（37 行样本）。
 * @param {HTMLElement} root 挂载容器
 * @param {{rows?: typeof SAMPLE_ROWS, initialWidth?: number}} [options]
 */
export function createStudio(root, options = {}) {
  const rows = options.rows ?? SAMPLE_ROWS;
  const initialWidth = options.initialWidth ?? BASE_WIDTH;

  root.classList.add('studio');
  root.style.width = `${initialWidth}px`;

  const list = document.createElement('div');
  list.className = 'sample-list';
  root.appendChild(list);

  const rowViews = rows.map((row) => {
    const view = createSampleRow(row, initialWidth);
    list.appendChild(view.article);
    return view;
  });

  let currentWidth = initialWidth;

  /**
   * 同批换宽：一次写入全部 37 行。纯写阶段，禁止在此读取布局属性。
   * @param {number} nextWidth 制作台新宽度（整数 px）
   */
  function applyWidthBatch(nextWidth) {
    if (!Number.isInteger(nextWidth) || nextWidth < 1) {
      throw new Error(`换宽目标必须是正整数像素，收到 ${String(nextWidth)}`);
    }
    currentWidth = nextWidth;
    root.style.width = `${nextWidth}px`;

    for (const view of rowViews) {
      const { row, ruler } = view;
      const rulerWidth = nextWidth - row.sidebar; // 侧栏行扣除固定 5px
      if (rulerWidth <= 0) throw new Error(`${row.id} 标尺宽度 ${rulerWidth} 非正`);

      applyRulerWidth(ruler, rulerWidth, row.columns, row.dir);
      const widthLabel = view.article.querySelector('[data-role="ruler-width"]');
      if (widthLabel) widthLabel.textContent = String(rulerWidth);
    }
  }

  return {
    root,
    list,
    rowViews,
    applyWidthBatch,
    get width() {
      return currentWidth;
    },
  };
}

/**
 * 构建朴素反例基准夹具（独立于制作台，避免污染主界面）。
 *
 * 精确复现题面“37 行样本经历 38 次浏览器布局”：
 *   对 37 行逐行“写标尺宽度 → 读 offsetWidth”，每次写后读都强制一次同步布局
 *   （共 37 次）；循环结束后再读一次 document.body.offsetHeight 收尾（第 38 次）。
 *
 * @param {HTMLElement} container
 * @param {{rows?: typeof SAMPLE_ROWS, width?: number}} [options]
 */
export function createNaiveBenchmark(container, options = {}) {
  const rows = options.rows ?? SAMPLE_ROWS;
  const initialWidth = options.width ?? BASE_WIDTH;

  container.classList.add('bench-fixture');
  container.innerHTML = '';

  const views = rows.map((row) => {
    const view = createSampleRow(row, initialWidth);
    container.appendChild(view.article);
    return view;
  });

  /**
   * @param {number} nextWidth
   * @returns {number} 收尾读取的 body 高度（同时构成第 38 次布局）
   */
  function runNaiveSwitch(nextWidth) {
    for (const view of views) {
      const rulerWidth = nextWidth - view.row.sidebar;
      view.ruler.style.width = `${rulerWidth}px`;
      // 写后立即读：强制浏览器为该行（及整份文档）完成一次布局。
      const actual = view.ruler.offsetWidth;
      view.ruler.dataset.actualWidth = String(actual);
      // 把实测宽度回写进行内标签：这是真实的布局失效写入，
      // 使下一行的读取（以及循环后的终局读取）各自对应一次原生布局。
      const widthLabel = view.article.querySelector('[data-role="ruler-width"]');
      if (widthLabel) widthLabel.textContent = String(actual);
    }
    // 循环外的一次终局读取：冲刷最后一行标签回写造成的失效 → 第 38 次布局。
    return document.body.offsetHeight;
  }

  /** 同一夹具上的优化批处理版本，用于同条件对照。 */
  function runBatchedSwitch(nextWidth) {
    for (const view of views) {
      const rulerWidth = nextWidth - view.row.sidebar;
      applyRulerWidth(view.ruler, rulerWidth, view.row.columns, view.row.dir);
      const widthLabel = view.article.querySelector('[data-role="ruler-width"]');
      if (widthLabel) widthLabel.textContent = String(rulerWidth);
    }
  }

  return { container, views, runNaiveSwitch, runBatchedSwitch };
}
