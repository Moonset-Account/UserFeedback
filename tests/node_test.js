#!/usr/bin/env node
/*
 * Node 零依赖核验运行器（不联网、不安装包）。
 *
 * 背景：headless Chrome 的启动在受限权限模式下可能被拦截，本运行器用一份
 * 最小 DOM 垫片加载与浏览器完全相同的 js/keyboard.js，执行与 tests/test.html
 * 同源的断言语义：
 *   - :disabled 按 HTML 规范模拟（fieldset disabled 对非 legend 后代传导）；
 *   - MutationObserver 按属性变更微任务交付模拟；
 *   - click() 对 :disabled 元素不派发事件。
 * 浏览器原生行为仍以 tests/test.html 为准（19 个用例），本文件是可在 Node 中
 * 直接复跑的等价逻辑核验，其中 iframe 入口冒烟在 Node 下标记跳过。
 */
'use strict';

const fs = require('fs');
const path = require('path');
const vm = require('vm');

/* ---------------- 最小 DOM 垫片 ---------------- */

const observerQueue = [];
const microtask = (fn) => Promise.resolve().then(fn);

class ClassList {
  constructor() { this._set = new Set(); }
  add(c) { this._set.add(c); }
  remove(c) { this._set.delete(c); }
  toggle(c, force) {
    const has = this._set.has(c);
    const next = force === undefined ? !has : Boolean(force);
    if (next) this._set.add(c); else this._set.delete(c);
    return next;
  }
  contains(c) { return this._set.has(c); }
}

class EventTargetShim {
  constructor() { this._listeners = new Map(); }
  addEventListener(type, fn) {
    if (!this._listeners.has(type)) this._listeners.set(type, new Set());
    this._listeners.get(type).add(fn);
  }
  removeEventListener(type, fn) {
    const set = this._listeners.get(type);
    if (set) set.delete(fn);
  }
  dispatchEvent(event) {
    event.target = event.target || this;
    if (event.currentTarget === null) event.currentTarget = this;
    const set = this._listeners.get(event.type);
    if (set) {
      for (const fn of Array.from(set)) {
        event.currentTarget = this;
        fn.call(this, event);
      }
    }
    return true;
  }
}

class ElementShim extends EventTargetShim {
}

class NodeShim extends ElementShim {
  constructor(tagName) {
    super();
    this.tagName = String(tagName || 'div').toUpperCase();
    this.children = [];
    this.parentNode = null;
    this.attributes = new Map();
    this.classList = new ClassList();
    this.style = {};
    this.dataset = {};
    this._textContent = '';
    this._observers = [];
  }

  get className() { return Array.from(this.classList._set).join(' '); }
  set className(value) {
    this.classList = new ClassList();
    String(value).split(/\s+/).filter(Boolean).forEach((c) => this.classList.add(c));
  }

  appendChild(child) {
    child.parentNode = this;
    this.children.push(child);
    return child;
  }

  setAttribute(name, value) {
    const prev = this.attributes.get(name) || null;
    this.attributes.set(name, String(value));
    if (name === 'class') {
      this.classList = new ClassList();
      String(value).split(/\s+/).filter(Boolean).forEach((c) => this.classList.add(c));
    }
    if (name.startsWith('data-')) {
      this.dataset[name.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = String(value);
    }
    if (prev !== String(value)) this._notifyAttribute(name);
  }

  getAttribute(name) {
    return this.attributes.has(name) ? this.attributes.get(name) : null;
  }

  hasAttribute(name) { return this.attributes.has(name); }

  removeAttribute(name) {
    if (this.attributes.has(name)) {
      this.attributes.delete(name);
      this._notifyAttribute(name);
    }
  }

  get disabled() { return this.hasAttribute('disabled'); }
  set disabled(value) {
    if (value) this.setAttribute('disabled', '');
    else this.removeAttribute('disabled');
  }

  get textContent() {
    if (this.children.length === 0) return this._textContent;
    return this.children.map((c) => c.textContent).join('');
  }
  set textContent(value) {
    this.children = [];
    this._textContent = String(value);
  }

  get innerHTML() {
    return this.children.map((c) => '<' + c.tagName.toLowerCase() + '>').join('');
  }
  set innerHTML(_value) {
    this.children = [];
    this._textContent = '';
  }

  closest(selector) {
    const tag = selector.replace(/[^a-z]/gi, '').toUpperCase();
    let node = this;
    while (node) {
      if (node.tagName === tag) return node;
      node = node.parentNode;
    }
    return null;
  }

  querySelector(selector) {
    return querySelectorAllShim(this, selector)[0] || null;
  }

  querySelectorAll(selector) {
    return querySelectorAllShim(this, selector);
  }

  _notifyAttribute(name) {
    let node = this;
    while (node) {
      for (const ob of node._observers) {
        if (ob.opts.attributes && (!ob.opts.attributeFilter ||
            ob.opts.attributeFilter.indexOf(name) >= 0)) {
          observerQueue.push({ ob: ob, record: { type: 'attributes', attributeName: name, target: this } });
        }
      }
      node = node.parentNode;
    }
    if (observerQueue.length) {
      microtask(flushObservers);
    }
  }
}

function flushObservers() {
  const pending = observerQueue.splice(0, observerQueue.length);
  const byObserver = new Map();
  for (const item of pending) {
    if (!byObserver.has(item.ob)) byObserver.set(item.ob, []);
    byObserver.get(item.ob).push(item.record);
  }
  for (const [ob, records] of byObserver) ob.callback(records);
}

class MutationObserverShim {
  constructor(callback) { this.callback = callback; this.opts = null; this.target = null; }
  observe(target, opts) {
    this.target = target;
    this.opts = opts || {};
    target._observers.push(this);
  }
  disconnect() {
    if (this.target) {
      const i = this.target._observers.indexOf(this);
      if (i >= 0) this.target._observers.splice(i, 1);
    }
  }
}

class CustomEventShim {
  constructor(type, init) {
    this.type = type;
    this.detail = (init && init.detail) || null;
    this.bubbles = Boolean(init && init.bubbles);
    this.target = null;
    this.currentTarget = null;
  }
}

function isInLegend(node) {
  let cur = node.parentNode;
  while (cur) {
    if (cur.tagName === 'LEGEND') return true;
    cur = cur.parentNode;
  }
  return false;
}

/* 仅支持本项目实际用到的选择器：标签、.class、#id 及后代组合 */
function matchSimple(node, token) {
  if (token.startsWith('.')) return node.classList.contains(token.slice(1));
  if (token.startsWith('#')) return node.getAttribute('id') === token.slice(1);
  return node.tagName === token.toUpperCase();
}

function matchesChain(node, chain) {
  let cur = node;
  for (let i = chain.length - 1; i >= 0; i--) {
    if (!cur || cur.tagName === undefined) return false;
    if (!matchSimple(cur, chain[i])) {
      // 同名标签可能嵌套（如 fieldset 内的 fieldset 不存在，但通用处理更稳）
      return false;
    }
    if (i > 0) {
      let ancestor = cur.parentNode;
      while (ancestor && !matchesChain(ancestor, chain.slice(0, i))) {
        ancestor = ancestor.parentNode;
      }
      return Boolean(ancestor);
    }
    cur = cur.parentNode;
  }
  return true;
}

function querySelectorAllShim(root, selector) {
  const chains = selector.split(',').map((s) => s.trim().split(/\s+/));
  const out = [];
  const walk = (node) => {
    for (const child of node.children) {
      if (chains.some((chain) => matchesChain(child, chain))) out.push(child);
      walk(child);
    }
  };
  walk(root);
  return out;
}

function isEffectivelyDisabled(node) {
  if (node.tagName === 'BUTTON') {
    if (node.hasAttribute('disabled')) return true;
    if (isInLegend(node)) return false;
    let cur = node.parentNode;
    while (cur) {
      if (cur.tagName === 'FIELDSET' && cur.hasAttribute('disabled')) return true;
      cur = cur.parentNode;
    }
  }
  return false;
}

class ButtonShim extends NodeShim {
  constructor() {
    super('button');
    this.type = 'button';
  }
  matches(selector) {
    if (selector === ':disabled') return isEffectivelyDisabled(this);
    throw new Error('垫片仅支持 :disabled 选择器: ' + selector);
  }
  click() {
    if (isEffectivelyDisabled(this)) return; // 规范：禁用元素不派发 click
    this.dispatchEvent(new CustomEventShim('click', { bubbles: true }));
  }
}

function createElement(tag) {
  const t = tag.toLowerCase();
  if (t === 'button') return new ButtonShim();
  return new NodeShim(t);
}

const documentShim = {
  createElement,
  createTextNode(text) { const n = new NodeShim('#text'); n._textContent = String(text); return n; }
};

function getComputedStyleShim(el) {
  // 仅需模拟 styles.css 中 fieldset[disabled] .keys { display:none }
  let fieldset = null;
  let cur = el.parentNode;
  while (cur) {
    if (cur.tagName === 'FIELDSET') { fieldset = cur; break; }
    cur = cur.parentNode;
  }
  if (el.classList.contains('keys') && fieldset && fieldset.hasAttribute('disabled')) {
    return { display: 'none' };
  }
  return { display: 'flex' };
}

/* ---------------- 加载生产代码 js/keyboard.js ---------------- */

const sandbox = {
  window: {},
  document: documentShim,
  Element: ElementShim,
  MutationObserver: MutationObserverShim,
  CustomEvent: CustomEventShim,
  console: console,
  setTimeout: (fn) => { Promise.resolve().then(fn); return 0; }, // flushMutations 走微任务即可
  clearTimeout: () => {}
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);

const source = fs.readFileSync(path.join(__dirname, '..', 'js', 'keyboard.js'), 'utf8');
vm.runInContext(source, sandbox, { filename: 'keyboard.js' });
const KeyboardEngine = sandbox.KeyboardEngine;
const KeyboardView = sandbox.KeyboardView;

/* ---------------- 断言与测试（与 tests/test.html 同源） ---------------- */

let pass = 0, fail = 0, skip = 0;
const failures = [];
const tests = [];
function test(name, fn) { tests.push({ name, fn }); }
function assert(cond, msg) { if (!cond) throw new Error(msg || '断言失败'); }

function makeView(config) {
  const container = createElement('div');
  const engine = new KeyboardEngine(config || KeyboardEngine.createSampleConfig());
  const view = new KeyboardView(engine, container);
  return { engine, view, container };
}
function expectThrow(fn, fragment) {
  let threw = null;
  try { fn(); } catch (err) { threw = err; }
  assert(threw instanceof Error, '预期抛错但没有抛出');
  if (fragment) assert(threw.message.indexOf(fragment) >= 0,
    '错误信息应包含「' + fragment + '」，实际：' + threw.message);
}

test('样例初始化：两组各 17 键，组内编号 1（第二键）初始锁定，第一组活动', () => {
  const ctx = makeView();
  const e = ctx.engine;
  assert(e.getGroupIds().join(',') === 'A,B');
  assert(e.getKeyCount('A') === 17 && e.getKeyCount('B') === 17);
  assert(e.getActiveGroupId() === 'A');
  assert(e.isLocked('A', 1) && e.isLocked('B', 1));
  assert(!e.isLocked('A', 0) && !e.isLocked('B', 0));
  assert(ctx.view.getFieldset('A').disabled === false);
  assert(ctx.view.getFieldset('B').disabled === true);
});

test('有效禁用 = 组非活动 或 键锁定（:disabled 规范模拟）', () => {
  const { view } = makeView();
  assert(view.getKeyButton('A', 0).matches(':disabled') === false);
  assert(view.getKeyButton('A', 1).matches(':disabled') === true);
  for (let i = 0; i < 17; i++) assert(view.getKeyButton('B', i).matches(':disabled') === true);
  assert(view.getKeyButton('B', 0).disabled === false);
  assert(view.getKeyButton('B', 0).matches(':disabled') === true);
});

test('切换到第二组后：第二组可用且其 #1 仍锁定，第一组全体有效禁用', async () => {
  const { engine, view } = makeView();
  const r = await view.runTransaction(() => engine.switchGroup('B'));
  assert(r.result.changed === true);
  assert(engine.getActiveGroupId() === 'B');
  assert(view.getFieldset('B').disabled === false);
  assert(view.getFieldset('A').disabled === true);
  assert(view.getKeyButton('B', 0).matches(':disabled') === false);
  assert(view.getKeyButton('B', 1).matches(':disabled') === true);
  assert(engine.isLocked('B', 1) === true);
  for (let i = 0; i < 17; i++) assert(view.getKeyButton('A', i).matches(':disabled') === true);
});

test('17 键整组交接：disabled 属性实测变更恰好 2 处', async () => {
  const { engine, view } = makeView();
  const r = await view.runTransaction(() => engine.switchGroup('B'));
  assert(r.mutations === 2, '实际 ' + r.mutations);
});

test('题面路径：激活第二组期间后台解锁第一组 #1，切回后可用且第二组原 #1 锁定仍在', async () => {
  const { engine, view } = makeView();
  await view.runTransaction(() => engine.switchGroup('B'));
  const unlock = await view.runTransaction(() => engine.unlockKey('A', 1));
  assert(unlock.result.changed === true && unlock.mutations === 1, '实际 ' + unlock.mutations);
  assert(engine.isLocked('A', 1) === false);
  assert(view.getKeyButton('A', 1).disabled === false);
  assert(view.getKeyButton('A', 1).matches(':disabled') === true);
  const back = await view.runTransaction(() => engine.switchGroup('A'));
  assert(back.mutations === 2, '实际 ' + back.mutations);
  assert(view.getKeyButton('A', 1).matches(':disabled') === false);
  assert(view.getKeyButton('A', 0).matches(':disabled') === false);
  for (let i = 0; i < 17; i++) assert(view.getKeyButton('B', i).matches(':disabled') === true);
  assert(engine.isLocked('B', 1) === true);
  assert(view.getKeyButton('B', 1).disabled === true);
});

test('后台组单键状态变更持久化，下次展开呈现新状态', async () => {
  const { engine, view } = makeView();
  await view.runTransaction(() => engine.switchGroup('B'));
  await view.runTransaction(() => engine.unlockKey('A', 1));
  await view.runTransaction(() => engine.switchGroup('A'));
  assert(view.getSection('A').classList.contains('is-active'));
  assert(!view.getKeyButton('A', 1).classList.contains('is-locked'));
  assert(view.getKeyButton('A', 1).disabled === false);
});

test('37 键 × 2 组：交接仍恰好 2 处变更，74 个键状态全部吻合', async () => {
  const ctx = makeView(KeyboardEngine.createUniformConfig(2, 37, [1]));
  const { engine, view } = ctx;
  assert(engine.getKeyCount('A') === 37 && engine.getKeyCount('B') === 37);
  const r = await view.runTransaction(() => engine.switchGroup('B'));
  assert(r.mutations === 2, '实际 ' + r.mutations);
  for (const gid of ['A', 'B']) {
    const active = engine.isGroupActive(gid);
    for (let i = 0; i < 37; i++) {
      const expected = !active || engine.isLocked(gid, i);
      assert(view.getKeyButton(gid, i).matches(':disabled') === expected, gid + '#' + i);
    }
  }
  assert(view.getKeyButton('B', 1).matches(':disabled') === true);
  assert(view.getKeyButton('B', 0).matches(':disabled') === false);
});

test('切换到当前组是无操作：0 处变更', async () => {
  const { engine, view } = makeView();
  const r = await view.runTransaction(() => engine.switchGroup('A'));
  assert(r.result.changed === false && r.mutations === 0);
  assert(engine.getActiveGroupId() === 'A');
  assert(view.getFieldset('A').disabled === false && view.getFieldset('B').disabled === true);
});

test('同态重复锁定/解锁：0 处变更', async () => {
  const { engine, view } = makeView();
  const r1 = await view.runTransaction(() => engine.unlockKey('A', 0));
  const r2 = await view.runTransaction(() => engine.lockKey('A', 1));
  assert(r1.result.changed === false && r1.mutations === 0);
  assert(r2.result.changed === false && r2.mutations === 0);
});

test('活动组单键锁定/解锁：各 1 处变更，有效禁用即时翻转', async () => {
  const { engine, view } = makeView();
  const lock = await view.runTransaction(() => engine.lockKey('A', 5));
  assert(lock.result.changed && lock.mutations === 1);
  assert(view.getKeyButton('A', 5).matches(':disabled') === true);
  const unlock = await view.runTransaction(() => engine.unlockKey('A', 5));
  assert(unlock.result.changed && unlock.mutations === 1);
  assert(view.getKeyButton('A', 5).matches(':disabled') === false);
});

test('非活动组折叠，legend 标签不被禁用且可点击切回', async () => {
  const { engine, view } = makeView();
  await view.runTransaction(() => engine.switchGroup('B'));
  const hiddenRow = view.getFieldset('A').querySelector('.keys');
  assert(getComputedStyleShim(hiddenRow).display === 'none');
  assert(getComputedStyleShim(view.getSection('B').querySelector('.keys')).display !== 'none');
  const tabA = view.getSection('A').querySelector('.group-tab');
  assert(tabA.matches(':disabled') === false);
  tabA.click();
  await view.flushMutations();
  assert(engine.getActiveGroupId() === 'A');
  assert(getComputedStyleShim(view.getSection('A').querySelector('.keys')).display !== 'none');
});

test('有效键 click 触发 key-press；禁用键 click 不触发', () => {
  const { view } = makeView();
  let presses = 0;
  view.root.addEventListener('key-press', () => { presses += 1; });
  view.getKeyButton('A', 0).click();
  assert(presses === 1);
  view.getKeyButton('A', 1).click();
  view.getKeyButton('B', 0).click();
  view.getKeyButton('B', 1).click();
  assert(presses === 1, '实际 ' + presses);
});

test('后台锁定原本可用的键，展开后禁用（对称边界）', async () => {
  const { engine, view } = makeView();
  const lock = await view.runTransaction(() => engine.lockKey('B', 0));
  assert(lock.mutations === 1);
  assert(view.getKeyButton('B', 0).disabled === true);
  const sw = await view.runTransaction(() => engine.switchGroup('B'));
  assert(sw.mutations === 2);
  assert(view.getKeyButton('B', 0).matches(':disabled') === true);
  assert(view.getKeyButton('B', 2).matches(':disabled') === false);
});

test('多轮切换后引擎 isKeyEnabled 与 DOM :disabled 全量一致', async () => {
  const { engine, view } = makeView();
  for (const gid of ['B', 'A', 'B', 'A']) {
    await view.runTransaction(() => engine.switchGroup(gid));
    for (const groupId of ['A', 'B']) {
      for (let i = 0; i < engine.getKeyCount(groupId); i++) {
        assert(view.getKeyButton(groupId, i).matches(':disabled') ===
          !engine.isKeyEnabled(groupId, i), groupId + '#' + i);
      }
    }
  }
});

test('fieldset disabled 原生传导与 legend 例外', () => {
  const { view } = makeView();
  const b0 = view.getKeyButton('B', 0);
  assert(b0.disabled === false);
  assert(b0.closest('fieldset').disabled === true);
  assert(b0.matches(':disabled') === true);
  const legendTab = view.getSection('B').querySelector('legend .group-tab');
  assert(legendTab.matches(':disabled') === false);
});

test('事务返回值正确表达 changed 与 mutations', () => {
  const e = new KeyboardEngine(KeyboardEngine.createSampleConfig());
  assert(e.switchGroup('B').changed === true);
  assert(e.switchGroup('B').changed === false);
  assert(e.setKeyLocked('A', 1, false).changed === true);
  assert(e.setKeyLocked('A', 1, false).changed === false);
  assert(e.setKeyLocked('A', 1, true).changed === true);
});

test('非法配置与越界参数全部抛错', () => {
  expectThrow(() => new KeyboardEngine({}), '至少需要一个组');
  expectThrow(() => new KeyboardEngine({ groups: [] }), '至少需要一个组');
  expectThrow(() => new KeyboardEngine({
    groups: [{ id: 'A', keys: [{}] }, { id: 'A', keys: [{}] }]
  }), '唯一');
  expectThrow(() => new KeyboardEngine({
    groups: [{ id: 'A', keys: [{}] }], activeGroupId: 'X'
  }), '活动组');
  expectThrow(() => new KeyboardEngine({ groups: [{ id: 'A', keys: [] }] }), '至少需要一个键');
  const e = new KeyboardEngine(KeyboardEngine.createSampleConfig());
  expectThrow(() => e.switchGroup('Z'), '不存在');
  expectThrow(() => e.isLocked('A', 17), '越界');
  expectThrow(() => e.isLocked('C', 0), '不存在');
  expectThrow(() => e.setKeyLocked('A', -1, true), '越界');
  const ctx = makeView();
  expectThrow(() => ctx.view.getKeyButton('A', 99), '越界');
});

test('连续 5 次来回切换：每次 2 处，累计 10 处', async () => {
  const { engine, view } = makeView();
  let total = 0;
  for (const gid of ['B', 'A', 'B', 'A', 'B']) {
    const r = await view.runTransaction(() => engine.switchGroup(gid));
    assert(r.mutations === 2);
    total += r.mutations;
  }
  assert(total === 10, '实际 ' + total);
  assert(engine.getActiveGroupId() === 'B');
});

test('入口页面 iframe 冒烟（Node 环境跳过，浏览器 tests/test.html 第 19 例执行）', () => {
  throw new Error('SKIP: Node 无 iframe/真实渲染，该用例仅在浏览器测试页执行');
});

/* ---------------- 运行 ---------------- */

(async () => {
  for (let i = 0; i < tests.length; i++) {
    const t = tests[i];
    try {
      await t.fn();
      pass += 1;
      console.log('✓ %2d. %s', i + 1, t.name);
    } catch (err) {
      if (err.message.indexOf('SKIP:') === 0) {
        skip += 1;
        console.log('− %2d. [%s] %s', i + 1, '跳过', err.message);
      } else {
        fail += 1;
        failures.push({ name: t.name, error: err.message });
        console.log('✗ %2d. %s\n      └─ %s', i + 1, t.name, err.message);
      }
    }
  }
  console.log('\n总计 %d：通过 %d，失败 %d，跳过 %d', tests.length, pass, fail, skip);
  if (fail > 0) {
    console.log('\n失败明细：');
    failures.forEach((f) => console.log('  - %s: %s', f.name, f.error));
    process.exit(1);
  }
  console.log('\n全部断言通过（跳过项为浏览器专属用例，不影响结论）。');
})();
