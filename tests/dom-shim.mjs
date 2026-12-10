/* 测试用最小 DOM/浏览器桩: 仅实现视图脚本实际用到的 API。
 * 不模拟完整浏览器, 只提供: 元素树、事件、history、location、脚本加载钩子。 */

function camel(s) {
  return s.replace(/-([a-z])/g, (_, c) => c.toUpperCase());
}

class ClassList {
  constructor(el) { this.el = el; }
  _set() { return new Set(this.el.className.split(/\s+/).filter(Boolean)); }
  add(c) { const s = this._set(); s.add(c); this.el.className = [...s].join(' '); }
  remove(c) { const s = this._set(); s.delete(c); this.el.className = [...s].join(' '); }
  contains(c) { return this._set().has(c); }
}

export class El {
  constructor(tag, doc) {
    this.tagName = tag.toUpperCase();
    this.ownerDocument = doc;
    this.children = [];
    this.parentNode = null;
    this.attributes = {};
    this.listeners = {};
    this._text = '';
    this.className = '';
    this.hidden = false;
    this.value = undefined;
    this.dataset = {};
    this.classList = new ClassList(this);
    this.onload = null;
    this.onerror = null;
  }
  get id() { return this.attributes.id || ''; }
  set id(v) { this.attributes.id = String(v); }
  get src() { return this.attributes.src || ''; }
  set src(v) { this.attributes.src = String(v); }
  setAttribute(name, v) {
    this.attributes[name] = String(v);
    if (name.startsWith('data-')) this.dataset[camel(name.slice(5))] = String(v);
  }
  get textContent() {
    return this._text + this.children.map((c) => c.textContent).join('');
  }
  set textContent(v) {
    this.children = [];
    this._text = String(v);
  }
  appendChild(child) {
    child.parentNode = this;
    this.children.push(child);
    if (this.tagName === 'HEAD' && child.tagName === 'SCRIPT') {
      this.ownerDocument.onScriptAppend(child);
    }
    return child;
  }
  addEventListener(type, fn) {
    (this.listeners[type] ||= []).push(fn);
  }
  dispatch(type, event = {}) {
    event.type = type;
    event.target = event.target || this;
    for (const fn of this.listeners[type] || []) fn(event);
  }
  click() { this.dispatch('click'); }
  _walk(out) {
    for (const c of this.children) { out.push(c); c._walk(out); }
    return out;
  }
  _matches(sel) {
    if (sel.startsWith('#')) return this.id === sel.slice(1);
    if (sel.startsWith('.')) return this.classList.contains(sel.slice(1));
    if (sel.startsWith('[') && sel.endsWith(']')) {
      const name = sel.slice(1, -1);
      return name in this.attributes || camel(name.slice(5)) in this.dataset;
    }
    return this.tagName === sel.toUpperCase();
  }
  querySelectorAll(sel) {
    return this._walk([]).filter((e) => e._matches(sel));
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

export class DocumentShim {
  constructor() {
    this.onScriptAppend = () => {};
    this.documentElement = new El('html', this);
    this.head = new El('head', this);
    this.body = new El('body', this);
    this.documentElement.appendChild(this.head);
    this.documentElement.appendChild(this.body);
  }
  createElement(tag) { return new El(tag, this); }
  getElementById(id) {
    return this.documentElement._walk([]).find((e) => e.id === id) || null;
  }
  querySelectorAll(sel) { return this.documentElement.querySelectorAll(sel); }
}

export class HistoryShim {
  constructor(win) {
    this.win = win;
    this.entries = [];
    this.index = -1;
  }
  get length() { return this.entries.length; }
  get state() { return this.index >= 0 ? this.entries[this.index].state : null; }
  pushState(state, _t, url) {
    this.entries = this.entries.slice(0, this.index + 1);
    this.entries.push({ state: structuredClone(state), url });
    this.index++;
    this.win._setUrl(url);
  }
  replaceState(state, _t, url) {
    if (this.index < 0) { this.entries.push(null); this.index = 0; }
    this.entries[this.index] = { state: structuredClone(state), url };
    this.win._setUrl(url);
  }
  back() { if (this.index > 0) { this.index--; this._pop(); } }
  forward() { if (this.index < this.entries.length - 1) { this.index++; this._pop(); } }
  _pop() {
    const e = this.entries[this.index];
    this.win._setUrl(e.url);
    this.win.dispatch('popstate', { state: structuredClone(e.state) });
  }
}

export class WindowShim {
  constructor() {
    this.listeners = {};
    this.location = { hash: '' };
    this.document = new DocumentShim();
    this.history = new HistoryShim(this);
  }
  _setUrl(url) {
    const i = String(url).indexOf('#');
    this.location.hash = i >= 0 ? String(url).slice(i) : '';
  }
  addEventListener(type, fn) {
    (this.listeners[type] ||= []).push(fn);
  }
  dispatch(type, event = {}) {
    event.type = type;
    for (const fn of this.listeners[type] || []) fn(event);
  }
}
