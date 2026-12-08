/*
 * Node 纯逻辑冒烟测试（无 DOM、无网络）：
 *   node tests/node-smoke.js
 */
'use strict';

const assert = require('assert');
const { buildData, TreeModel } = require('../js/model.js');

let passed = 0;
function check(name, fn) {
  fn();
  passed++;
  console.log('  PASS ' + name);
}

check('32×32 数据：1024 个条目 id 全局唯一，跨组同名', function () {
  const data = buildData(32, 32);
  const ids = new Set();
  data.groups.forEach(function (g) {
    g.items.forEach(function (it) {
      assert.ok(!ids.has(it.id), 'id 重复：' + it.id);
      ids.add(it.id);
    });
  });
  assert.strictEqual(ids.size, 32 * 32);
  assert.strictEqual(data.groups[2].items[7].name, data.groups[30].items[7].name);
  assert.notStrictEqual(data.groups[2].items[7].id, data.groups[30].items[7].id);
});

check('展开三组：32 头 + 96 项 = 128 逻辑行', function () {
  const model = new TreeModel(buildData(32, 32));
  model.expand('g0');
  model.expand('g1');
  model.expand('g2');
  assert.strictEqual(model.rows.length, 128);
  assert.strictEqual(model.rows.filter(function (r) {
    return r.type === 'item';
  }).length, 96);
});

check('键盘逐行移动身份序列与名称无关', function () {
  const model = new TreeModel(buildData(32, 32));
  model.expand('g0');
  model.expand('g1');
  model.expand('g2');
  model.select('g0');
  const ids = [model.selectedId];
  for (let i = 0; i < model.rows.length - 1; i++) {
    model.move(1);
    ids.push(model.selectedId);
  }
  assert.deepStrictEqual(ids, model.rows.map(function (r) { return r.id; }));
  // 三次“条目 08”分别属于三个组
  const hits = ids.filter(function (id) {
    const row = model.rowById(id);
    return row.type === 'item' && row.name === '条目 08';
  });
  assert.deepStrictEqual(hits, ['g0/i7', 'g1/i7', 'g2/i7']);
});

check('折叠当前分组：选中身份回落分组头，不跳同名项', function () {
  const model = new TreeModel(buildData(32, 32));
  model.expand('g0');
  model.expand('g1');
  model.select('g0/i7');
  model.collapse('g0');
  assert.strictEqual(model.selectedId, 'g0');
  assert.strictEqual(model.rowById('g0').type, 'group');
});

check('Home/End 与边界钳制', function () {
  const model = new TreeModel(buildData(32, 32));
  model.home();
  assert.strictEqual(model.selectedId, 'g0');
  model.move(-1);
  assert.strictEqual(model.selectedId, 'g0');
  model.end();
  assert.strictEqual(model.selectedId, 'g31');
  model.move(1);
  assert.strictEqual(model.selectedId, 'g31');
});

check('45×45 全展开 2070 行，遍历无重复身份', function () {
  const model = new TreeModel(buildData(45, 45));
  for (let i = 0; i < 45; i++) {
    model.expand('g' + i);
  }
  assert.strictEqual(model.rows.length, 45 + 45 * 45);
  const seen = new Set();
  model.home();
  seen.add(model.selectedId);
  for (let i = 0; i < model.rows.length - 1; i++) {
    model.move(1);
    assert.ok(!seen.has(model.selectedId), '重复身份：' + model.selectedId);
    seen.add(model.selectedId);
  }
  assert.strictEqual(seen.size, 2070);
});

check('非法维度抛错', function () {
  assert.throws(function () { buildData(0, 1); });
  assert.throws(function () { buildData(1, 0); });
  assert.throws(function () { buildData(-2, 3); });
});

console.log('\nNode 冒烟测试全部通过：' + passed + ' 项\n');
