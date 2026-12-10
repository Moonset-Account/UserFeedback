/*
 * 校线网格 —— DOM 视图。
 *
 * 刷新契约（对应题面“交叉处不应短暂出现新旧坐标的拼合”）：
 *  1. 控制器先调用 model 层 applyPlan 改完两条线的坐标；
 *  2. 本视图在同一个同步调用内，仅对 plan.affected 中的格子各做一次
 *     textContent 赋值，赋的文本直接由新模型的两条坐标成对生成；
 *  3. 不存在“先写横后写竖”的两步路径，因此任何时刻被写入的文本
 *     要么完全是旧标签、要么完全是新标签，不会出现拼合。
 */
(function (root, factory) {
  const api = factory();
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  } else {
    root.CalGrid = Object.assign(root.CalGrid || {}, api);
  }
})(typeof self !== 'undefined' ? self : globalThis, function () {
  'use strict';

  const { labelFor } = (typeof module !== 'undefined' && module.exports)
    ? require('./model.js')
    : self.CalGrid;

  /**
   * 创建视图。
   * @param {Document} doc 真实 document 或测试用假 document
   * @param {object} model createModel 产出的模型
   */
  function createView(doc, model) {
    const n = model.n;
    const rootEl = doc.createElement('div');
    rootEl.className = 'cal-wrap';
    rootEl.style.setProperty('--n', String(n));

    // 行头（横线坐标）列：一个空位 + n 个行头
    const rowHeadCol = doc.createElement('div');
    rowHeadCol.className = 'cal-row-heads';
    const corner = doc.createElement('div');
    corner.className = 'cal-corner';
    rowHeadCol.appendChild(corner);

    const gridEl = doc.createElement('div');
    gridEl.className = 'cal-grid';

    const colHeadRow = doc.createElement('div');
    colHeadRow.className = 'cal-col-heads';

    const hHeaders = [];
    const vHeaders = [];
    const cells = [];

    for (let r = 0; r < n; r++) {
      for (let c = 0; c < n; c++) {
        const cell = doc.createElement('div');
        cell.className = 'cal-cell';
        cell.dataset.r = String(r);
        cell.dataset.c = String(c);
        cell.textContent = labelFor(model, r, c);
        gridEl.appendChild(cell);
        cells.push(cell);
      }
    }

    // 行头：横线当前坐标（不属于交叉点标签，不计入交叉点文本改写数）
    for (let r = 0; r < n; r++) {
      const head = doc.createElement('div');
      head.className = 'cal-h-head';
      head.dataset.r = String(r);
      head.textContent = String(model.h[r]);
      rowHeadCol.appendChild(head);
      hHeaders.push(head);
    }
    // 列头：竖线当前坐标
    for (let c = 0; c < n; c++) {
      const head = doc.createElement('div');
      head.className = 'cal-v-head';
      head.dataset.c = String(c);
      head.textContent = String(model.v[c]);
      colHeadRow.appendChild(head);
      vHeaders.push(head);
    }

    rootEl.appendChild(rowHeadCol);
    const right = doc.createElement('div');
    right.className = 'cal-main';
    right.appendChild(colHeadRow);
    right.appendChild(gridEl);
    rootEl.appendChild(right);

    function cellAt(r, c) {
      return cells[r * n + c];
    }

    /**
     * 按已落地的计划同步刷新视图。
     * 约定调用顺序：applyPlan(model, plan) 之后、浏览器把控制权交回事件循环之前。
     * @returns {number} 本次交叉点标签实际 textContent 写入次数
     */
    function renderPlan(plan) {
      let writes = 0;
      if (plan.noop) return 0; // 停在原位：零改写
      for (const { r, c } of plan.affected) {
        cellAt(r, c).textContent = labelFor(model, r, c);
        writes++;
      }
      if (plan.changedH) hHeaders[plan.hIndex].textContent = String(model.h[plan.hIndex]);
      if (plan.changedV) vHeaders[plan.vIndex].textContent = String(model.v[plan.vIndex]);
      return writes;
    }

    /** 全量重建（切换边长时使用）。 */
    function renderAll() {
      for (let r = 0; r < n; r++) {
        for (let c = 0; c < n; c++) {
          cellAt(r, c).textContent = labelFor(model, r, c);
        }
        hHeaders[r].textContent = String(model.h[r]);
        vHeaders[r].textContent = String(model.v[r]);
      }
    }

    return { root: rootEl, cells, hHeaders, vHeaders, cellAt, renderPlan, renderAll };
  }

  return { createView };
});
