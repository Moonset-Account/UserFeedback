/**
 * src/verify.js
 * 题面不变量的共享断言逻辑：页面内建自检与浏览器集成测试使用同一套检查，
 * 避免“测试与实现各说各话”。
 *
 * 每轮检查：
 *  1. 列表 DOM 顺序 === 脚本最新顺序（列表呈现最新顺序）；
 *  2. 唯一焦点行的业务编号 === 脚本焦点业务编号（焦点按业务编号移动）；
 *  3. aria-activedescendant 指向该焦点行节点（节点身份 + 无障碍焦点）；
 *  4. 输入框未提交文本 === 脚本 draft（未提交文本延续）；
 *  5. selectionStart/End/Direction 与脚本一致（选区起止与方向延续）；
 *  6. 焦点仍在组合输入框（列表轮换没有抢走焦点）；
 *  7. 本轮行节点插入次数 <= 1（插入预算，首次建立另计）。
 */

/**
 * 检查单轮应用后的全部状态，返回问题字符串数组（空数组表示通过）。
 * @param {{list:object, composition:object, input:HTMLInputElement}} appLike
 * @param {object} round 脚本轮次描述
 * @param {number} [insertCount] 本轮计量到的插入次数
 */
export function checkRoundState(appLike, round, insertCount = null) {
  const { list, composition, input } = appLike;
  const problems = [];

  // 1. 最新顺序
  const orderIds = typeof list.currentOrderIds === 'function'
    ? list.currentOrderIds()
    : Array.from(list.list.querySelectorAll(':scope > [data-row="true"]')).map((el) => el.dataset.bizId);
  if (JSON.stringify(orderIds) !== JSON.stringify(round.orderAfter)) {
    problems.push(`第 ${round.round} 轮：列表顺序与最新脚本顺序不一致`);
  }

  // 2/3. 焦点业务编号与 aria 关联
  const focusedRow = list.list.querySelector('[data-focused="true"]');
  if (!focusedRow) {
    problems.push(`第 ${round.round} 轮：没有 data-focused 行`);
  } else {
    if (focusedRow.dataset.bizId !== round.focusId) {
      problems.push(
        `第 ${round.round} 轮：焦点业务编号 ${focusedRow.dataset.bizId} != 期望 ${round.focusId}`,
      );
    }
    if (input.getAttribute('aria-activedescendant') !== focusedRow.id) {
      problems.push(`第 ${round.round} 轮：aria-activedescendant 未指向焦点行节点`);
    }
    const selected = focusedRow.getAttribute('aria-selected');
    if (selected !== 'true') {
      problems.push(`第 ${round.round} 轮：焦点行 aria-selected=${selected}，期望 true`);
    }
  }

  // 4. 未提交文本
  if (input.value !== round.draft) {
    problems.push(`第 ${round.round} 轮：未提交文本 "${input.value}" != 脚本 "${round.draft}"`);
  }

  // 5. 选区起止与方向
  const selection = composition.readSelection();
  if (selection.start !== round.selection.start) {
    problems.push(`第 ${round.round} 轮：selectionStart ${selection.start} != ${round.selection.start}`);
  }
  if (selection.end !== round.selection.end) {
    problems.push(`第 ${round.round} 轮：selectionEnd ${selection.end} != ${round.selection.end}`);
  }
  if (selection.direction !== round.selection.direction) {
    problems.push(
      `第 ${round.round} 轮：selectionDirection "${selection.direction}" != "${round.selection.direction}"`,
    );
  }

  // 6. 焦点不被列表抢走
  if (typeof document !== 'undefined' && document.activeElement !== input) {
    problems.push(`第 ${round.round} 轮：document.activeElement 不是组合输入框（焦点被列表抢走）`);
  }

  // 7. 插入预算
  if (insertCount !== null && insertCount > 1) {
    problems.push(`第 ${round.round} 轮：插入行节点 ${insertCount} 个，超过每轮最多 1 个的预算`);
  }

  return problems;
}

/**
 * 用给定组件同步跑完整段脚本并逐轮断言。
 * @param {object} appLike { list, composition, input, meter }
 * @param {import('./model.js').buildReplayScript} script
 */
export function runSyncReplayCheck(appLike, script) {
  const { meter } = appLike;
  meter?.beginReplay();

  const failures = [];
  const perRound = [];

  for (const round of script.rounds) {
    meter?.setRound(round.round);
    appLike.composition.apply(round);
    appLike.list.sync(round.orderAfter, round.focusId);

    const insertCount = meter ? meter.apiByRound[round.round - 1] ?? 0 : null;
    const problems = checkRoundState(appLike, round, insertCount);
    perRound.push({
      round: round.round,
      moverId: round.moverId,
      focusId: round.focusId,
      insertCount,
      ok: problems.length === 0,
      problems,
    });
    if (problems.length > 0) {
      failures.push(...problems.map((problem) => `[r${round.round}] ${problem}`));
    }
  }

  return {
    ok: failures.length === 0,
    checkedRounds: script.rounds.length,
    failures,
    perRound,
    metrics: meter ? meter.summary() : null,
  };
}

/** 捕获 业务编号 -> 行节点 的身份快照。 */
export function captureRowIdentity(listElement) {
  return new Map(
    Array.from(listElement.querySelectorAll(':scope > [data-row="true"]')).map((el) => [
      el.dataset.bizId,
      el,
    ]),
  );
}

/** 比较两份身份快照：返回仍为同一节点实例的业务编号数量。 */
export function countSameNodeIdentity(before, afterRows) {
  let same = 0;
  for (const [bizId, element] of before) {
    const current = afterRows.get(bizId);
    if (current === element) {
      same += 1;
    }
  }
  return same;
}
