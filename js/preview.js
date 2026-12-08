/**
 * preview.js —— 纸样预览编排：测量 → 纯 JS 分页 → 批量渲染。
 * 两种版宽共用同一批块对象；缩窄版心后重新测量并重新分页。
 */
import { WIDTHS, generateGroups, generatePageHeights, flattenGroups } from './data.js';
import { PatternMeasurer } from './measurer.js';
import { LayoutCounter } from './layout-counter.js';
import { paginate, assertInvariants, BLOCK_GAP } from './paginator.js';

export function createPreview(containerEl, measureHostEl, options = {}) {
  const groups = options.groups || generateGroups();
  const pageHeights = options.pageHeights || generatePageHeights();
  const counter = options.counter || new LayoutCounter('preview-measure');
  const measurer = new PatternMeasurer(measureHostEl, counter);
  const baseBlocks = flattenGroups(groups);

  const state = {
    widthIndex: 0,
    resultByWidth: new Map(),
  };

  /** 某版宽下的完整流程：写 → 读（1 次布局）→ 纯 JS 分页。 */
  function runForWidth(widthIndex) {
    const width = WIDTHS[widthIndex].value;
    // 每个版宽使用独立块副本，保留各自真实高度。
    const blocks = baseBlocks.map((b) => ({ ...b }));

    if (!state.resultByWidth.has(widthIndex) && state.resultByWidth.size === 0) {
      measurer.mount(blocks, width);
    } else {
      measurer.setWidth(width);
    }

    const heights = measurer.measure(); // 每次调用仅 1 次浏览器布局
    measurer.applyHeights(blocks, heights);

    const result = paginate(blocks, pageHeights, BLOCK_GAP);
    const invariantErrors = assertInvariants(result, blocks, pageHeights, BLOCK_GAP);
    state.resultByWidth.set(widthIndex, { blocks, result, width, invariantErrors });
    return { blocks, result, width, invariantErrors };
  }

  function switchWidth(widthIndex) {
    state.widthIndex = widthIndex;
    const cached = state.resultByWidth.get(widthIndex);
    const run = cached || runForWidth(widthIndex);
    render(containerEl, run.result, pageHeights, widthIndex);
    return {
      blocks: run.blocks,
      result: run.result,
      width: run.width,
      layoutCount: counter.count,
      invariantErrors: run.invariantErrors,
      fromCache: Boolean(cached),
    };
  }

  function initial() {
    return switchWidth(0);
  }

  return { groups, pageHeights, counter, state, runForWidth, switchWidth, initial, measurer };
}

/** 批量渲染：仅 DOM 写入（DocumentFragment 一次性 append），不做布局读取。 */
function render(containerEl, result, pageHeights, widthIndex) {
  const frag = document.createDocumentFragment();

  const summary = document.createElement('div');
  summary.className = 'page-summary';
  summary.textContent = `当前版宽：${WIDTHS[widthIndex].label} ｜ 共 ${result.pages.length} 页 ｜ 块数 ${
    result.pages.reduce((n, p) => n + p.blocks.length, 0)
  }`;
  frag.appendChild(summary);

  result.pages.forEach((page) => {
    const sheet = document.createElement('section');
    sheet.className = 'sheet';
    sheet.style.minHeight = `${page.availableHeight}px`;

    const head = document.createElement('div');
    head.className = 'sheet-head';
    head.textContent = `第 ${page.index + 1} 页 ｜ 可用高度 ${page.availableHeight}px ｜ 容纳 ${page.blocks.length} 块`;
    sheet.appendChild(head);

    page.blocks.forEach((b) => {
      const el = document.createElement(b.type === 'heading' ? 'h3' : 'p');
      el.className = `block block-${b.type}`;
      el.textContent = b.text;
      el.style.minHeight = `${b.height}px`; // 用真实测量高度保持分页视觉一致
      el.title = `实测高度 ${b.height.toFixed(2)}px`;
      sheet.appendChild(el);
    });

    frag.appendChild(sheet);
  });

  containerEl.innerHTML = '';
  containerEl.appendChild(frag);
}
