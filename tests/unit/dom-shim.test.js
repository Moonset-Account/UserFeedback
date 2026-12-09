/**
 * tests/unit/dom-shim.test.js
 * 轻量 DOM 契约测试（Node 内运行，不依赖浏览器/网络）：
 * 用一个最小 DOM 实现执行“真实的” src 组件模块
 * （candidate-list / rebuild-list / metrics / composition / engine /
 *  verify / keyboard），验证 32/45 轮核心编排与计数口径。
 *
 * 注意：这不是真实浏览器测试；选区方向归一化、MutationObserver 投递时序、
 * CDP 驱动等以 tests/browser/browser-suite.js + run-browser-tests.mjs
 * 在本机 Chrome 中的结果为准（见 README“测试分层”）。
 */

import test from 'node:test';
import assert from 'node:assert/strict';

// ---------------------------------------------------------------------------
// 最小 DOM 实现（仅覆盖被测模块用到的接口）
// ---------------------------------------------------------------------------

class ShimClassList {
  constructor(element) {
    this.element = element;
    this.set = new Set();
  }
  add(...names) {
    for (const name of names) this.set.add(name);
    this.element._syncClassAttribute();
  }
  remove(...names) {
    for (const name of names) this.set.delete(name);
    this.element._syncClassAttribute();
  }
  toggle(name, force) {
    const shouldAdd = force === undefined ? !this.set.has(name) : Boolean(force);
    if (shouldAdd) this.add(name);
    else this.remove(name);
    return shouldAdd;
  }
  contains(name) {
    return this.set.has(name);
  }
}

class ShimElement {
  constructor(tagName) {
    this.nodeType = 1;
    this.tagName = String(tagName).toUpperCase();
    this.children = [];
    this.attributes = {};
    // 模拟真实 DOMStringMap：dataset.fooBar 读写穿透到 data-foo-bar 属性。
    const kebab = (key) => key.replace(/[A-Z]/g, (ch) => `-${ch.toLowerCase()}`);
    this.dataset = new Proxy({}, {
      get: (_target, key) => (typeof key === 'string' ? this.getAttribute(`data-${kebab(key)}`) : undefined),
      set: (_target, key, value) => {
        this.setAttribute(`data-${kebab(key)}`, String(value));
        return true;
      },
      has: (_target, key) => this.getAttribute(`data-${kebab(key)}`) !== null,
    });
    this.classList = new ShimClassList(this);
    this.listeners = {};
    this.parentNode = null;
    this.id = '';
    this.textContent = '';
    this.value = '';
    this.tabIndex = null;
    this.style = {};
    this._observers = [];
  }

  _syncClassAttribute() {
    this.attributes.class = [...this.classList.set].join(' ');
  }

  setAttribute(name, value) {
    const text = String(value);
    this.attributes[name] = text;
    if (name === 'id') this.id = text;
    if (name === 'class') {
      this.classList.set = new Set(text.split(/\s+/).filter(Boolean));
    }
  }

  getAttribute(name) {
    return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null;
  }

  removeAttribute(name) {
    delete this.attributes[name];
    if (name === 'id') this.id = '';
  }

  addEventListener(type, fn) {
    (this.listeners[type] ??= []).push(fn);
  }

  removeEventListener(type, fn) {
    this.listeners[type] = (this.listeners[type] || []).filter((item) => item !== fn);
  }

  dispatchEvent(event) {
    event.target = this;
    for (const fn of [...(this.listeners[event.type] || [])]) {
      fn(event);
    }
    return true;
  }

  focus() {
    document.activeElement = this;
  }

  setSelectionRange(start, end, direction) {
    this._selectionStart = start;
    this._selectionEnd = end;
    this._selectionDirection = direction || 'none';
  }

  get selectionStart() {
    return this._selectionStart ?? 0;
  }
  get selectionEnd() {
    return this._selectionEnd ?? 0;
  }
  get selectionDirection() {
    return this._selectionDirection ?? 'none';
  }

  append(...nodes) {
    for (const node of nodes) this.appendChild(node);
    return undefined;
  }

  appendChild(child) {
    return this._insertAt(child, this.children.length);
  }

  insertBefore(child, reference) {
    let index = this.children.indexOf(reference);
    if (reference !== null && reference !== undefined && index === -1) {
      throw new Error('insertBefore: reference node is not a child');
    }
    if (reference === null || reference === undefined) index = this.children.length;
    return this._insertAt(child, index);
  }

  replaceChildren(...nodes) {
    for (const child of this.children.slice()) this._removeChild(child);
    for (const node of nodes) this.appendChild(node);
  }

  remove() {
    if (this.parentNode) this.parentNode._removeChild(this);
  }

  _insertAt(child, index) {
    if (child.parentNode) child.parentNode._removeChild(child);
    child.parentNode = this;
    this.children.splice(index, 0, child);
    this._emitMutation([{ addedNodes: [child], removedNodes: [] }]);
    return child;
  }

  _removeChild(child) {
    const index = this.children.indexOf(child);
    if (index === -1) return;
    this.children.splice(index, 1);
    child.parentNode = null;
    this._emitMutation([{ addedNodes: [], removedNodes: [child] }]);
  }

  _emitMutation(records) {
    for (const observer of this._observers) {
      observer._queue(records);
    }
    // 事件冒泡到祖先上的 observer（本测试中 observer 挂在列表容器，变更也发生在容器）
    let parent = this.parentNode;
    while (parent) {
      for (const observer of parent._observers) observer._queue(records);
      parent = parent.parentNode;
    }
  }

  get firstChild() {
    return this.children[0] || null;
  }

  querySelector(selector) {
    return queryAll(this, selector)[0] || null;
  }

  querySelectorAll(selector) {
    return queryAll(this, selector);
  }
}

class ShimDocument {
  constructor() {
    this.activeElement = null;
    this.body = new ShimElement('body');
  }
  createElement(tag) {
    return new ShimElement(tag);
  }
  getElementById(id) {
    return this._byId?.get(id) || null;
  }
}

const document = new ShimDocument();
globalThis.document = document;
globalThis.Node = { ELEMENT_NODE: 1 };

class ShimMutationObserver {
  constructor(callback) {
    this.callback = callback;
    this.records = [];
    this.timer = null;
  }
  observe(target) {
    target._observers.push(this);
  }
  disconnect() {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
  }
  _queue(records) {
    this.records.push(...records);
    if (this.timer === null) {
      this.timer = setTimeout(() => {
        this.timer = null;
        const batch = this.records;
        this.records = [];
        this.callback(batch);
      }, 0);
    }
  }
}
globalThis.MutationObserver = ShimMutationObserver;

class ShimInputEvent {
  constructor(type, init = {}) {
    this.type = type;
    this.bubbles = Boolean(init.bubbles);
    this.cancelable = Boolean(init.cancelable);
    this.inputType = init.inputType || '';
    this.data = init.data ?? null;
  }
}
globalThis.InputEvent = ShimInputEvent;

class ShimKeyboardEvent {
  constructor(type, init = {}) {
    this.type = type;
    this.key = init.key || '';
    this.bubbles = Boolean(init.bubbles);
    this.cancelable = Boolean(init.cancelable);
  }
  preventDefault() {
    this.defaultPrevented = true;
  }
}
globalThis.KeyboardEvent = ShimKeyboardEvent;

// --- 极简选择器：支持 tag/.class/[attr]/[attr="v"] 与 :scope、>、空格后代 ---
function matchCompound(element, compound) {
  if (compound === ':scope') return true;
  let rest = compound;
  if (rest.startsWith('.')) {
    return element.classList.contains(rest.slice(1));
  }
  if (rest.startsWith('[')) {
    const match = rest.match(/^\[([\w-]+)(?:="([^"]*)")?\]$/);
    if (!match) return false;
    const [, name, value] = match;
    return value === undefined ? element.getAttribute(name) !== null : element.getAttribute(name) === value;
  }
  return element.tagName === rest.toUpperCase();
}

function collectDescendants(element, output) {
  for (const child of element.children) {
    output.push(child);
    collectDescendants(child, output);
  }
}

function queryAll(root, selector) {
  const tokens = selector.trim().match(/:scope|>|[^\s>]+/g) || [];
  // 解析为 [{compound, combinator}]，第一个 token 前的组合子视为“从 root 后代”
  let current = [root];
  let index = 0;
  if (tokens[0] === ':scope') {
    current = [root];
    index = 1;
  }
  let pendingCombinator = ' ';
  const results = [];
  while (index < tokens.length) {
    const token = tokens[index];
    if (token === '>') {
      pendingCombinator = '>';
      index += 1;
      continue;
    }
    const compound = token;
    const next = [];
    for (const node of current) {
      if (pendingCombinator === '>') {
        for (const child of node.children) {
          if (matchCompound(child, compound)) next.push(child);
        }
      } else {
        const descendants = [];
        collectDescendants(node, descendants);
        for (const descendant of descendants) {
          if (matchCompound(descendant, compound)) next.push(descendant);
        }
      }
    }
    current = next;
    results.push(...current);
    pendingCombinator = ' ';
    index += 1;
  }
  // 单 compound（无组合子）时上面已收集；多段时返回最后一段命中。
  return results;
}

// ---------------------------------------------------------------------------
// 引入真实组件模块（全局 DOM 桩已就位）
// ---------------------------------------------------------------------------

const { buildReplayScript, businessId } = await import('../../src/model.js');
const { KeyedCandidateList } = await import('../../src/candidate-list.js');
const { RebuildCandidateList } = await import('../../src/rebuild-list.js');
const { CompositionInput } = await import('../../src/composition.js');
const { InsertionMeter } = await import('../../src/metrics.js');
const { ScenarioEngine } = await import('../../src/engine.js');
const { checkRoundState, captureRowIdentity } = await import('../../src/verify.js');
const { bindCandidateKeyboard } = await import('../../src/keyboard.js');

function mountFixture({ mode = 'keyed', poolSize = 32 } = {}) {
  const input = new ShimElement('input');
  const list = new ShimElement('div');
  list.setAttribute('role', 'listbox');
  const pool = Array.from({ length: poolSize }, (_, i) => {
    const bizNo = i + 1;
    return { id: businessId(bizNo), bizNo, label: `候选${bizNo}`, reading: `syn-${bizNo}` };
  });
  const meter = new InsertionMeter(list);
  meter.setPhase('init');
  const ListCtor = mode === 'rebuild' ? RebuildCandidateList : KeyedCandidateList;
  const candidateList = new ListCtor(list, { inputEl: input, candidates: pool, meter });
  const composition = new CompositionInput(input);
  input.focus();
  meter.beginReplay();
  return { input, list, pool, meter, candidateList, composition, appLike: { list: candidateList, composition, input } };
}

// ---------------------------------------------------------------------------
// 测试
// ---------------------------------------------------------------------------

test('DOM-shim：Keyed 32 轮全部不变量 + 每轮插入 1 + 身份稳定 + 零新建', () => {
  const fx = mountFixture({ mode: 'keyed', poolSize: 32 });
  const script = buildReplayScript({ rounds: 32, poolSize: 32 });
  const before = captureRowIdentity(fx.list);
  const engine = new ScenarioEngine({ list: fx.candidateList, composition: fx.composition, meter: fx.meter, script });

  const failures = [];
  for (const round of script.rounds) {
    const report = engine.step();
    failures.push(...checkRoundState(fx.appLike, round, report.insertCount));
    assert.ok(fx.meter.apiByRound[round.round - 1] <= 1, `r${round.round} budget`);
  }
  assert.deepEqual(failures, [], failures.join('\n'));

  const summary = fx.meter.summary();
  assert.equal(summary.apiMaxPerRound, 1);
  assert.equal(summary.replayApiTotal, 32);
  assert.equal(summary.replayCreated, 0);
  assert.equal(summary.initCreated, 32);
  assert.equal(summary.rowCount, 32);
  let same = 0;
  for (const [id, element] of before) {
    if (fx.candidateList.getRowElement(id) === element) same += 1;
  }
  assert.equal(same, 32);
});

test('DOM-shim：Keyed 45 轮焦点回绕、预算与耗时', () => {
  const fx = mountFixture({ mode: 'keyed', poolSize: 32 });
  const script = buildReplayScript({ rounds: 45, poolSize: 32 });
  const engine = new ScenarioEngine({ list: fx.candidateList, composition: fx.composition, meter: fx.meter, script });
  const t0 = Date.now();
  const failures = [];
  for (const round of script.rounds) {
    const report = engine.step();
    failures.push(...checkRoundState(fx.appLike, round, report.insertCount));
  }
  assert.deepEqual(failures, [], failures.join('\n'));
  assert.ok(Date.now() - t0 < 1000);
  const summary = fx.meter.summary();
  assert.equal(summary.apiMaxPerRound, 1);
  assert.equal(summary.replayApiTotal, 45);
  assert.equal(summary.replayCreated, 0);
});

test('DOM-shim：Rebuild 32 轮精确 1024 插入/新建且身份全换', async () => {
  const fx = mountFixture({ mode: 'rebuild', poolSize: 32 });
  await fx.meter.flush();
  const before = captureRowIdentity(fx.list);
  const script = buildReplayScript({ rounds: 32, poolSize: 32 });
  const engine = new ScenarioEngine({ list: fx.candidateList, composition: fx.composition, meter: fx.meter, script });
  const failures = [];
  for (const round of script.rounds) {
    const report = engine.step();
    // 缺陷实现只做“功能状态延续”检查；预算违反是它的预期症状，由下面的计数断言核对。
    failures.push(...checkRoundState(fx.appLike, round));
    assert.equal(report.insertCount, 32, `缺陷实现第 ${round.round} 轮应插入 32 行`);
  }
  assert.deepEqual(failures, [], failures.join('\n'));
  const summary = fx.meter.summary();
  assert.equal(summary.replayApiTotal, 1024);
  assert.equal(summary.replayCreated, 1024);
  assert.equal(summary.apiMaxPerRound, 32);
  assert.equal(summary.rowCount, 32);
  let same = 0;
  for (const [id, element] of before) {
    if (fx.candidateList.getRowElement(id) === element) same += 1;
  }
  assert.equal(same, 0);
});

test('DOM-shim：单候选边界 0 插入', () => {
  const fx = mountFixture({ mode: 'keyed', poolSize: 1 });
  const script = buildReplayScript({ rounds: 32, poolSize: 1 });
  const engine = new ScenarioEngine({ list: fx.candidateList, composition: fx.composition, meter: fx.meter, script });
  engine.playInstant();
  const summary = fx.meter.summary();
  assert.equal(summary.apiMaxPerRound, 0);
  assert.equal(summary.replayApiTotal, 0);
  assert.equal(summary.rowCount, 1);
});

test('DOM-shim：键盘绑定驱动焦点与 aria 关联', () => {
  const fx = mountFixture({ mode: 'keyed', poolSize: 8 });
  const selected = [];
  bindCandidateKeyboard(fx.input, fx.candidateList, { onSelect: (id) => selected.push(id) });
  fx.candidateList.setFocus(businessId(1));
  fx.input.dispatchEvent(new ShimKeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true }));
  assert.equal(fx.candidateList.getFocusId(), businessId(2));
  assert.equal(fx.input.getAttribute('aria-activedescendant'), `candidate-row-${businessId(2)}`);
  fx.input.dispatchEvent(new ShimKeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
  assert.deepEqual(selected, [businessId(2)]);
});
