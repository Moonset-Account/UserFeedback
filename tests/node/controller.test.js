'use strict';

/*
 * 控制器集成测试（Node 侧，假 DOM）：
 * 走与浏览器完全相同的 createApp -> sendNotification -> model -> view 链路，
 * 覆盖题面样例、计数、noop、边界网格与 loadGrid 切换。
 */

const { test } = require('node:test');
const assert = require('node:assert/strict');
const { createDocument, FakeElement } = require('./fake-dom.js');

// 浏览器 UMD 脚本在 Node 中依次挂载到 globalThis.CalGrid
require('../../src/model.js');
require('../../src/view.js');
require('../../src/controller.js');

function makeHost() {
  const host = new FakeElement('div');
  host.removeChild = function (child) {
    const i = this.children.indexOf(child);
    if (i >= 0) this.children.splice(i, 1);
  };
  return host;
}

test('控制器：题面样例首轮 5 次改写、重发 0 次，通知计数为 2', () => {
  const host = makeHost();
  const app = CalGrid.createApp(host, 3, createDocument());
  assert.equal(host.children.length, 1);

  const first = app.sendNotification(1, 10, 2, 20);
  assert.equal(first.writes, 5);
  assert.equal(app.view.cellAt(1, 2).textContent, '横10｜竖20');

  const second = app.sendNotification(1, 10, 2, 20);
  assert.equal(second.plan.noop, true);
  assert.equal(second.writes, 0);

  assert.deepEqual(
    { n: app.stats.notifications, moves: app.stats.moves, noops: app.stats.noops, writes: app.stats.cellWrites },
    { n: 2, moves: 1, noops: 1, writes: 5 }
  );
});

test('控制器：单线位移写入 n，noop 不写，累计写入与历史记录一致', () => {
  const app = CalGrid.createApp(makeHost(), 4, createDocument());
  const onlyH = app.sendNotification(0, 55, 1, app.model.v[1]);
  assert.equal(onlyH.writes, 4);
  const onlyV = app.sendNotification(0, app.model.h[0], 2, 66);
  assert.equal(onlyV.writes, 4);
  const none = app.sendNotification(0, app.model.h[0], 2, app.model.v[2]);
  assert.equal(none.writes, 0);
  assert.equal(app.stats.cellWrites, 8);
  assert.equal(app.stats.history.length, 3);
  assert.equal(app.stats.history[2].noop, true);
});

test('控制器：n=17 与 n=37 双线位移均为 2n-1，且所有标签与模型一致', () => {
  for (const n of [17, 37]) {
    const app = CalGrid.createApp(makeHost(), n, createDocument());
    const result = app.sendNotification(2, 300, n - 1, 400);
    assert.equal(result.writes, 2 * n - 1);
    for (let r = 0; r < n; r++) {
      for (let c = 0; c < n; c++) {
        assert.equal(app.view.cellAt(r, c).textContent, app.labelFor(r, c));
      }
    }
  }
});

test('控制器：loadGrid 切换边长后状态与计数全部重置', () => {
  const host = makeHost();
  const app = CalGrid.createApp(host, 3, createDocument());
  app.sendNotification(1, 10, 2, 20);
  assert.equal(app.model.n, 3);
  app.loadGrid(37);
  assert.equal(app.model.n, 37);
  assert.equal(host.children.length, 1);
  assert.equal(app.stats.notifications, 0);
  assert.equal(app.stats.cellWrites, 0);
  assert.equal(app.view.cells.length, 37 * 37);
  assert.equal(app.view.cellAt(0, 0).textContent, '横0｜竖0');
});

test('控制器：非法通知抛错且不改变计数', () => {
  const app = CalGrid.createApp(makeHost(), 3, createDocument());
  assert.throws(() => app.sendNotification(9, 1, 0, 1));
  assert.equal(app.stats.notifications, 0);
});
