/* 页面装配：合成配置、操作面板接线、操作级 disabled 变更计数。 */
(function () {
  'use strict';

  const root = document.getElementById('keyboard-root');
  const meta = document.getElementById('mutation-meta');
  const logEl = document.getElementById('event-log');
  const lines = [];

  let engine;
  let view;

  function log(message) {
    const time = new Date().toLocaleTimeString();
    lines.unshift('[' + time + '] ' + message);
    logEl.textContent = lines.slice(0, 20).join('\n');
  }

  function setMeta(mutations, note) {
    meta.textContent = '本次操作 disabled 变更：' + mutations + ' 处' + (note ? '（' + note + '）' : '');
  }

  /** 把一次用户操作包成事务：重置计数 -> 执行 -> 等观察器落账 -> 展示实测变更数。 */
  async function transaction(note, action) {
    const outcome = await view.runTransaction(action);
    setMeta(outcome.mutations, note);
    return outcome;
  }

  function build(config) {
    engine = new KeyboardEngine(config);
    view = new KeyboardView(engine, root);
    setMeta(0, '初始渲染不计入事务');

    root.addEventListener('key-press', function (event) {
      log('按下 ' + event.detail.groupId + ' 组 #' + event.detail.index +
        '（有效可用的键才可能触发点击）');
    });
  }

  document.getElementById('btn-switch-b').addEventListener('click', async function () {
    const outcome = await transaction('整组交接预算 ≤ 2', function () {
      return engine.switchGroup('B');
    });
    log('切换到第二组：' + (outcome.result.changed ? '已交接' : '已是当前组，无操作'));
  });

  document.getElementById('btn-switch-a').addEventListener('click', async function () {
    const outcome = await transaction('整组交接预算 ≤ 2', function () {
      return engine.switchGroup('A');
    });
    log('切回第一组：' + (outcome.result.changed ? '已交接' : '已是当前组，无操作'));
  });

  // 题面关键路径：第二组处于后台（非活动）时，单独解锁第一组 #1。
  // 本页操作按钮按当前活动组语义提供：对“另一组”的 #1 做后台解锁。
  document.getElementById('btn-unlock-bg').addEventListener('click', async function () {
    const targetId = engine.getActiveGroupId() === 'A' ? 'B' : 'A';
    const wasLocked = engine.isLocked(targetId, 1);
    const outcome = await transaction('单键变更预算 1', function () {
      return engine.unlockKey(targetId, 1);
    });
    log('在后台解锁 ' + targetId + ' 组 #1：' +
      (outcome.result.changed ? '状态已变更' : (wasLocked ? '未变化' : '本就未锁定')));
  });

  document.getElementById('btn-lock-a1').addEventListener('click', async function () {
    const outcome = await transaction('单键变更预算 1', function () {
      return engine.lockKey('A', 1);
    });
    log('重新锁定第一组 #1：' + (outcome.result.changed ? '已锁定' : '本就锁定'));
  });

  document.getElementById('btn-rebuild-37').addEventListener('click', function () {
    // 37 键整组：仅第二键（编号 1）初始锁定
    build(KeyboardEngine.createUniformConfig(2, 37, [1]));
    log('已重建为 37 键 × 2 组，每组 #1 初始锁定');
  });

  document.getElementById('btn-rebuild-sample').addEventListener('click', function () {
    build(KeyboardEngine.createSampleConfig());
    log('已恢复题面样例：17 键 × 2 组，每组 #1 初始锁定');
  });

  // 暴露给自动化测试/控制台核验
  window.__app = {
    get engine() { return engine; },
    get view() { return view; }
  };

  build(KeyboardEngine.createSampleConfig());
})();
