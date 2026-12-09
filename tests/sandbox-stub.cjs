/*
 * 测试用最小 DOM 桩（仅用于 Node 端运行真实壳层与面板脚本，非产品代码）。
 * 刻意不提供 document.cookie / localStorage / indexedDB：
 * 产品脚本一旦触碰这些 API 就会抛错，从而通过测试守住“纯内存、无持久化”的边界。
 */
'use strict';

function createElement(tag) {
  const node = {
    tagName: String(tag).toUpperCase(),
    children: [],
    attrs: {},
    dataset: {},
    style: {},
    _listeners: {},
    hidden: false,
    textContent: '',
    value: '',
    placeholder: '',
    className: '',
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; },
    appendChild(child) { this.children.push(child); return child; },
    addEventListener(type, fn) { (this._listeners[type] = this._listeners[type] || []).push(fn); },
    click() {
      return Promise.all((this._listeners.click || []).map((fn) => fn({ type: 'click', target: this })));
    }
  };
  return node;
}

function createDocument(elementsById) {
  const head = createElement('head');
  return {
    head,
    getElementById(id) {
      if (!elementsById[id]) elementsById[id] = createElement('div');
      return elementsById[id];
    },
    createElement,
    querySelectorAll() { return []; } // 壳内联脚本执行时再覆盖
  };
}

module.exports = { createElement, createDocument };
