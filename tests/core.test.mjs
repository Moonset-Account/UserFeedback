/*
 * core.test.mjs — Node 内置测试运行器，零第三方依赖
 * 运行：node tests/core.test.mjs
 *
 * 覆盖：
 *  - 32 组与 45 组的完整数据最小化（内部/禁用/未勾选/重复值/legend 获准输入）
 *  - 模拟真实 DOM 的边界条件（fieldset 禁用豁免链、空值、按钮、password 等）
 *  - 切换录入状态后快照不被后续篡改影响
 *  - 性能：大表单收集耗时
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { performance } from 'node:perf_hooks';

const require = createRequire(import.meta.url);
const Core = require('../js/core.js');
const Fixtures = require('../js/fixtures.js');

/* ---------- 极简 DOM 桩，仅实现 core.js 实际使用的接口 ---------- */
class El {
  constructor(tag, attrs = {}) {
    this.nodeType = 1;
    this.tagName = tag.toUpperCase();
    this.children = [];
    this.parentElement = null;
    this.options = [];
    this.dataset = {};
    this._disabled = false;
    this._attrs = new Map(Object.entries(attrs));
    this.name = attrs.name || '';
    this.type = attrs.type || (tag === 'input' ? 'text' : '');
    this.value = attrs.value ?? '';
    this.checked = !!attrs.checked;
    this.multiple = !!attrs.multiple;
    this.selected = !!attrs.selected;
  }
  get disabled() { return this._disabled; }
  set disabled(v) { this._disabled = !!v; }
  hasAttribute(a) { return this._attrs.has(a); }
  setAttribute(a, v) { this._attrs.set(a, v); }
  appendChild(c) {
    // 只维护直接父节点；祖先链通过 parentElement 逐级向上自然形成
    c.parentElement = this;
    this.children.push(c);
    if (this.tagName === 'SELECT' && c.tagName === 'OPTION') this.options.push(c);
    return c;
  }
  contains(c) {
    if (c === this) return true;
    const walk = (node) => {
      for (const ch of node.children) {
        if (ch === c) return true;
        if (walk(ch)) return true;
      }
      return false;
    };
    return walk(this);
  }
  get elements() {
    // 模拟 HTMLFormElement.elements：按文档树顺序的全部可列名控件后代
    const out = [];
    const walk = (node) => {
      for (const ch of node.children) {
        if (ch.tagName !== 'FIELDSET' && ch.tagName !== 'LEGEND') out.push(ch);
        walk(ch);
      }
    };
    walk(this);
    return out;
  }
}

class MockForm {
  constructor(els) { this._els = els; }
  get elements() { return this._els; }
}

function formFrom(els) {
  const form = new El('form');
  for (const e of els) form.appendChild(e);
  return new MockForm(els);
}

/* ---------- 夹具驱动的主测试（32 / 45 组） ---------- */
for (const n of [32, 45]) {
  test(`合成 ${n} 组：描述符收集结果与独立推导完全一致`, () => {
    const descriptors = Fixtures.buildDescriptors(n);
    const got = Core.collectFromDescriptors(descriptors);
    const want = Fixtures.expectedPairs(n);
    assert.deepEqual(got, want);
    assert.equal(got.length, 5 * n, '每组恰有 5 个合法键值对（含 1 个重复值对）');
  });

  test(`合成 ${n} 组：${n} 个内部字段值无一泄漏，内部项计数为 0`, () => {
    const got = Core.collectFromDescriptors(Fixtures.buildDescriptors(n));
    const secrets = Fixtures.secretValues(n);
    for (const s of secrets) assert.ok(!got.some((p) => p.value === s), '泄漏: ' + s);
    const joined = JSON.stringify(got);
    assert.ok(!joined.includes(Fixtures.SECRET_MARKER), '回执文本中出现不可外发标记');
    assert.equal(got.filter((p) => p.name.startsWith('internal.')).length, 0);
  });

  test(`合成 ${n} 组：多选重复值个数正确（每组 beta 出现 2 次）`, () => {
    const got = Core.collectFromDescriptors(Fixtures.buildDescriptors(n));
    const betaCount = got.filter((p) => p.value === 'beta').length;
    assert.equal(betaCount, 2 * n);
  });

  test(`合成 ${n} 组：真实 DOM 渲染后收集结果一致（含禁用 fieldset legend 豁免）`, () => {
    const doc = new (class {
      createElement(tag) { return new El(tag); }
    })();
    const form = Fixtures.buildForm(doc, n);
    const got = Core.collectReceipt(form);
    assert.deepEqual(got, Fixtures.expectedPairs(n));
    // legend 获准输入必须在；locked/frozen 禁用输入必须不在
    const names = new Set(got.map((p) => p.name));
    assert.ok(names.has('g0.legend_note'));
    assert.ok(!names.has('g0.locked_note'));
    assert.ok(!names.has('g0.frozen'));
  });
}

/* ---------- 边界条件：模拟 DOM ---------- */
test('边界：禁用 fieldset 第一个 legend 内的输入不受禁用，主体输入受禁用', () => {
  const form = new El('form');
  const fs = new El('fieldset'); fs.disabled = true;
  const legend = new El('legend');
  const legendInput = new El('input', { type: 'text', name: 'allowed', value: 'yes' });
  legend.appendChild(legendInput);
  const bodyInput = new El('input', { type: 'text', name: 'blocked', value: 'no' });
  fs.appendChild(legend);
  fs.appendChild(bodyInput);
  form.appendChild(fs);
  const mock = new MockForm([legendInput, bodyInput]);

  assert.equal(Core.disabledByFieldset(legendInput), false);
  assert.equal(Core.disabledByFieldset(bodyInput), true);
  assert.deepEqual(Core.collectReceipt(mock), [{ name: 'allowed', value: 'yes' }]);
});

test('边界：嵌套禁用 fieldset 中，只有各 fieldset 自己的第一个 legend 可豁免', () => {
  const outer = new El('fieldset'); outer.disabled = true;
  const outerLegend = new El('legend');
  const outerInput = new El('input', { type: 'text', name: 'outerLegend', value: 'a' });
  outerLegend.appendChild(outerInput);
  const inner = new El('fieldset'); inner.disabled = true;
  const innerLegend = new El('legend');
  const innerInput = new El('input', { type: 'text', name: 'innerLegend', value: 'b' });
  innerLegend.appendChild(innerInput);
  const deepInput = new El('input', { type: 'text', name: 'deep', value: 'c' });
  inner.appendChild(innerLegend);
  inner.appendChild(deepInput);
  outer.appendChild(outerLegend);
  outer.appendChild(inner);

  assert.equal(Core.disabledByFieldset(outerInput), false);
  assert.equal(Core.disabledByFieldset(innerInput), false);
  assert.equal(Core.disabledByFieldset(deepInput), true);
});

test('边界：未勾选 checkbox/radio 不外发，勾选才外发', () => {
  const els = [
    new El('input', { type: 'checkbox', name: 'c1', checked: false, value: 'x' }),
    new El('input', { type: 'checkbox', name: 'c2', checked: true, value: 'y' }),
    new El('input', { type: 'radio', name: 'r1', checked: false, value: 'off' }),
    new El('input', { type: 'radio', name: 'r1', checked: true, value: 'on' }),
  ];
  assert.deepEqual(Core.collectReceipt(formFrom(els)), [
    { name: 'c2', value: 'y' },
    { name: 'r1', value: 'on' },
  ]);
});

test('边界：hidden、internal. 前缀、data-internal 三类内部字段全部剔除', () => {
  const hidden = new El('input', { type: 'hidden', name: 'h', value: 'secret' });
  const prefixed = new El('input', { type: 'text', name: 'internal.x', value: 'secret' });
  const marked = new El('input', { type: 'text', name: 'm', value: 'secret' });
  marked.setAttribute('data-internal', '');
  assert.deepEqual(Core.collectReceipt(formFrom([hidden, prefixed, marked])), []);
  assert.equal(Core.isInternalControl(hidden), true);
  assert.equal(Core.isInternalControl(prefixed), true);
  assert.equal(Core.isInternalControl(marked), true);
});

test('边界：空值文本、submit/button/reset/password/file 均不外发', () => {
  const els = [
    new El('input', { type: 'text', name: 'empty', value: '' }),
    new El('input', { type: 'password', name: 'pw', value: 'hunter2' }),
    new El('input', { type: 'submit', name: 'go', value: '提交' }),
    new El('button', { type: 'button', name: 'b' }),
    new El('input', { type: 'file', name: 'upload' }),
  ];
  assert.deepEqual(Core.collectReceipt(formFrom(els)), []);
});

test('边界：直接 disabled 的控件即使有值也不外发', () => {
  const el = new El('input', { type: 'text', name: 'frozen', value: 'secret' });
  el.disabled = true;
  assert.deepEqual(Core.collectReceipt(formFrom([el])), []);
});

test('边界：无名控件跳过；多选按 option 顺序产出，重复值逐个保留', () => {
  const noName = new El('input', { type: 'text', value: 'x' });
  const sel = new El('select', { name: 'p', multiple: true });
  sel.options = [
    { value: 'a', selected: false },
    { value: 'b', selected: true },
    { value: 'b', selected: true },
    { value: 'c', selected: false },
  ];
  assert.deepEqual(Core.collectReceipt(formFrom([noName, sel])), [
    { name: 'p', value: 'b' },
    { name: 'p', value: 'b' },
  ]);
});

test('边界：顺序严格按控件枚举顺序，跨类型交错也不重排', () => {
  const els = [
    new El('input', { type: 'text', name: 'a', value: '1' }),
    new El('input', { type: 'checkbox', name: 'b', checked: true, value: '2' }),
    new El('input', { type: 'text', name: 'c', value: '3' }),
  ];
  assert.deepEqual(Core.collectReceipt(formFrom(els)).map((p) => p.name), ['a', 'b', 'c']);
});

test('快照语义：先收集再篡改表单，已收集回执不受影响（模拟切换录入状态）', () => {
  const el = new El('input', { type: 'text', name: 'note', value: 'original' });
  const form = formFrom([el]);
  const snapshot = Core.collectReceipt(form);
  el.value = 'TAMPERED-AFTER-SNAPSHOT';
  assert.deepEqual(snapshot, [{ name: 'note', value: 'original' }]);
  assert.deepEqual(Core.collectReceipt(form), [{ name: 'note', value: 'TAMPERED-AFTER-SNAPSHOT' }]);
});

test('buildSubmission：携带 clientToken 且条目被字符串化', () => {
  const sub = Core.buildSubmission([{ name: 'n', value: 1 }], 't_x');
  assert.equal(sub.clientToken, 't_x');
  assert.deepEqual(sub.entries, [{ name: 'n', value: '1' }]);
  const auto = Core.buildSubmission([]);
  assert.match(auto.clientToken, /^t_/);
});

test('性能：45 组大表单（400+ 控件）收集耗时远低于 100ms', () => {
  const descriptors = Fixtures.buildDescriptors(45);
  assert.ok(descriptors.length >= 400);
  const t0 = performance.now();
  for (let i = 0; i < 100; i++) Core.collectFromDescriptors(descriptors);
  const avg = (performance.now() - t0) / 100;
  assert.ok(avg < 100, `平均耗时 ${avg.toFixed(2)}ms 超出预算`);
});
