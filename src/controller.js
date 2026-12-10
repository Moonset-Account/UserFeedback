/*
 * 应用控制器：把“一次通知”固定为单一入口 sendNotification。
 * 无论来自表单按钮还是拖拽释放，都走同一条路径：
 *   createPlan（纯计算）-> applyPlan（先改模型）-> renderPlan（同步原子刷新视图）
 * 因此所有交叉点标签在同一轮同步任务内成对换成新坐标，无中间拼合态。
 */
(function (globalRef, factory) {
  const api = factory(
    (typeof module !== 'undefined' && module.exports)
      ? Object.assign(require('./model.js'), require('./view.js'))
      : globalRef.CalGrid,
    globalRef
  );
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
    globalRef.CalGrid = Object.assign(globalRef.CalGrid || {}, api);
  } else {
    globalRef.CalGrid = Object.assign(globalRef.CalGrid || {}, api);
  }
})(typeof self !== 'undefined' ? self : globalThis, function (CalGrid, globalRef) {
  'use strict';

  const { createModel, createPlan, applyPlan, labelFor } = CalGrid;
  const { createView } = CalGrid;

  function initialPositions(n) {
    return Array.from({ length: n }, (_, i) => i);
  }

  function createApp(container, n, doc) {
    doc = doc || globalRef.document;
    let model = createModel(n, initialPositions(n), initialPositions(n));
    let view = createView(doc, model);
    container.appendChild(view.root);

    const stats = {
      notifications: 0, // 收到的通知总数（含停在原位）
      moves: 0,         // 确有位移的通知数
      noops: 0,         // 停在原位的通知数
      cellWrites: 0,    // 累计交叉点文本写入数
      lastWrites: 0,
      history: []
    };

    function sendNotification(hIndex, hTarget, vIndex, vTarget) {
      const plan = createPlan(model, hIndex, hTarget, vIndex, vTarget);
      applyPlan(model, plan);            // 1. 两条线坐标先全部落地
      const writes = view.renderPlan(plan); // 2. 视图同步原子刷新

      stats.notifications++;
      stats.lastWrites = writes;
      stats.cellWrites += writes;
      if (plan.noop) stats.noops++;
      else stats.moves++;
      stats.history.push({
        seq: stats.notifications,
        hIndex, hFrom: plan.hFrom, hTo: plan.hTo,
        vIndex, vFrom: plan.vFrom, vTo: plan.vTo,
        writes,
        noop: plan.noop
      });

      return { plan, writes };
    }

    function loadGrid(nextN) {
      container.removeChild(view.root);
      model = createModel(nextN, initialPositions(nextN), initialPositions(nextN));
      view = createView(doc, model);
      container.appendChild(view.root);
      stats.notifications = 0;
      stats.moves = 0;
      stats.noops = 0;
      stats.cellWrites = 0;
      stats.lastWrites = 0;
      stats.history.length = 0;
      return { model, view };
    }

    return {
      get model() { return model; },
      get view() { return view; },
      stats,
      sendNotification,
      loadGrid,
      labelFor: (r, c) => labelFor(model, r, c)
    };
  }

  return { createApp };
});
