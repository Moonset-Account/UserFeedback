/*
 * 最小假 DOM（仅用于 Node 单元测试）：
 *  - textContent 的每次赋值都会被 setter 捕获，从而精确统计“文本改写次数”；
 *  - 保留初始构建时的写入，便于断言初始标签。
 */
'use strict';

class FakeElement {
  constructor(tagName) {
    this.tagName = tagName;
    this.className = '';
    this.dataset = {};
    this.children = [];
    this._textContent = '';
    this.writes = []; // 每次 textContent 赋值的快照
    this.style = {
      _props: {},
      setProperty(name, value) {
        this._props[name] = value;
      }
    };
  }

  set textContent(value) {
    this._textContent = String(value);
    this.writes.push(this._textContent);
  }

  get textContent() {
    return this._textContent;
  }

  appendChild(child) {
    this.children.push(child);
    return child;
  }
}

function createDocument() {
  return {
    createElement(tagName) {
      return new FakeElement(tagName);
    }
  };
}

module.exports = { createDocument, FakeElement };
