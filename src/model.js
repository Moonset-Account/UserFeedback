/*
 * 校线网格 —— 纯数据模型与移动计划（无 DOM 依赖，可在 Node 与浏览器中复用）。
 *
 * 语义：
 *  - n 根横线、n 根竖线，各自持有一个整数坐标。
 *  - 一次“通知”只涉及一根横线 (hIndex -> hTarget) 和一根竖线 (vIndex -> vTarget)。
 *  - 线停在原坐标时通知依然成立（noop），但不产生任何交叉点改写。
 *  - 交叉点 (r, c) 的标签同时由横线 r 与竖线 c 的当前坐标成对生成。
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

  function assert(condition, message) {
    if (!condition) throw new Error(message);
  }

  function isInt(value) {
    return Number.isInteger(value);
  }

  /**
   * 创建网格模型。
   * @param {number} n 边长（题面要求 17..37；3 用于随附样例）
   * @param {number[]} hPositions 横线初始坐标，长度 n
   * @param {number[]} vPositions 竖线初始坐标，长度 n
   */
  function createModel(n, hPositions, vPositions) {
    assert(isInt(n) && n >= 1, '边长 n 必须是 >= 1 的整数');
    assert(Array.isArray(hPositions) && hPositions.length === n, '横线初始坐标长度必须为 n');
    assert(Array.isArray(vPositions) && vPositions.length === n, '竖线初始坐标长度必须为 n');
    assert(hPositions.every(isInt) && vPositions.every(isInt), '所有坐标必须是整数');
    return {
      n,
      h: hPositions.slice(),
      v: vPositions.slice()
    };
  }

  /** 交叉点标签文本：两条线的坐标始终成对出现。 */
  function labelFor(model, r, c) {
    return '横' + model.h[r] + '｜竖' + model.v[c];
  }

  /**
   * 计算一次通知的移动计划（不修改模型）。
   *
   * 受影响交叉点 = 发生位移的横线所在整行 ∪ 发生位移的竖线所在整列：
   *   两线均位移：n + n - 1 = 2n-1（交叉格去重一次）
   *   仅一线位移：n
   *   均停在原位：0（noop，通知仍记录）
   */
  function createPlan(model, hIndex, hTarget, vIndex, vTarget) {
    const n = model.n;
    assert(isInt(hIndex) && hIndex >= 0 && hIndex < n, '横线序号越界');
    assert(isInt(vIndex) && vIndex >= 0 && vIndex < n, '竖线序号越界');
    assert(isInt(hTarget) && isInt(vTarget), '目标坐标必须是整数');

    const hFrom = model.h[hIndex];
    const vFrom = model.v[vIndex];
    const changedH = hFrom !== hTarget;
    const changedV = vFrom !== vTarget;
    const affected = [];

    if (changedH) {
      for (let c = 0; c < n; c++) affected.push({ r: hIndex, c });
    }
    if (changedV) {
      for (let r = 0; r < n; r++) {
        if (r === hIndex && changedH) continue; // 交叉格已计入行内，保证每格至多改写一次
        affected.push({ r, c: vIndex });
      }
    }

    const writes = (changedH ? n : 0) + (changedV ? n : 0) - (changedH && changedV ? 1 : 0);

    return {
      hIndex,
      hFrom,
      hTo: hTarget,
      changedH,
      vIndex,
      vFrom,
      vTo: vTarget,
      changedV,
      noop: !changedH && !changedV,
      affected,
      writes
    };
  }

  /** 按计划把新坐标写入模型（必须在视图刷新前完成，保证视图读到的成对坐标一致）。 */
  function applyPlan(model, plan) {
    model.h[plan.hIndex] = plan.hTo;
    model.v[plan.vIndex] = plan.vTo;
    return model;
  }

  /** 一次完整通知：生成计划并落地到模型；视图层随后按 plan.affected 原子刷新。 */
  function notify(model, hIndex, hTarget, vIndex, vTarget) {
    const plan = createPlan(model, hIndex, hTarget, vIndex, vTarget);
    applyPlan(model, plan);
    return plan;
  }

  return { createModel, labelFor, createPlan, applyPlan, notify };
});
