/*
 * core.js — 回执数据最小化与序列化核心（无外部依赖，浏览器 / Node 通用）
 *
 * 规则（仅依据题面）：
 *  1. 只允许外发“当前选中的公开选项”与“公开文本”；
 *  2. 内部字段（hidden、data-internal、internal. 前缀名）一律不进入回执；
 *  3. 禁用控件不进入回执；处于禁用 fieldset 内的控件同样禁用，
 *     但该 fieldset 第一个 legend 内的控件按 HTML 规范不受 fieldset 禁用影响；
 *  4. 多选的重复值按选项顺序逐个保留，重复个数必须可被服务端原样读回；
 *  5. 未勾选的 checkbox / radio 不外发；空值文本不外发。
 */
/*
 * 同时兼容浏览器全局、CommonJS（createRequire）与原生 ESM 加载：
 * ESM 环境没有 module/exports，挂到 globalThis；CJS 环境写 module.exports。
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  root.ReceiptCore = api;
})(typeof self !== 'undefined' ? self : globalThis, function () {
  'use strict';

  const INTERNAL_PREFIX = 'internal.';
  const TEXT_TYPES = new Set([
    'text', 'search', 'url', 'email', 'tel', 'number',
    'date', 'time', 'datetime-local', 'month', 'week', 'color'
  ]);
  const SKIP_TYPES = new Set(['submit', 'button', 'reset', 'image', 'file', 'password']);

  function isInternalControl(el) {
    if (!el || el.nodeType !== 1) return false;
    if (el.type === 'hidden') return true;
    if (typeof el.hasAttribute === 'function' && el.hasAttribute('data-internal')) return true;
    return typeof el.name === 'string' && el.name.startsWith(INTERNAL_PREFIX);
  }

  /*
   * 按 HTML 规范查找 fieldset 的“第一个 legend 后代”：
   * 树前序遍历中第一个 legend 元素（不限于直接子节点），其内部控件不受该 fieldset 禁用影响。
   * 不依赖 querySelector，保证 Node 等非完整 DOM 环境也可运行；
   * 不进入嵌套 fieldset，其 legend 归属内层 fieldset 自己。
   */
  function firstLegendDescendant(fieldset) {
    const stack = [];
    for (let i = fieldset.children.length - 1; i >= 0; i--) stack.push(fieldset.children[i]);
    while (stack.length) {
      const node = stack.pop();
      if (node.tagName === 'LEGEND') return node;
      if (node.tagName === 'FIELDSET') continue;
      for (let i = node.children.length - 1; i >= 0; i--) stack.push(node.children[i]);
    }
    return null;
  }

  /*
   * 还原 HTML 规范中 fieldset[disabled] 的生效范围：
   * 沿祖先链向上，每个禁用 fieldset 都会禁用其内部控件，唯一例外是
   * 该 fieldset 第一个 legend 元素的后代控件（题面“第一段说明内有一个获准输入”）。
   *
   * 嵌套禁用 fieldset 时，内层 fieldset 的首 legend 后代已被内层豁免，
   * 外层 fieldset 不得再次将其禁用——只要元素被链上任一禁用 fieldset 的
   * 首 legend 覆盖即视为豁免；否则遇到第一个不豁免的禁用 fieldset 即判定禁用。
   */
  function disabledByFieldset(el) {
    let node = el.parentElement;
    while (node && node.tagName !== 'FORM') {
      if (node.tagName === 'FIELDSET' && node.disabled) {
        const legend = firstLegendDescendant(node);
        if (legend && legend.contains(el)) return false; // 被本层 legend 豁免
        return true;                                       // 本层禁用且未豁免
      }
      node = node.parentElement;
    }
    return false;
  }

  function effectiveDisabled(el) {
    return !!el.disabled || disabledByFieldset(el);
  }

  /* DOM 元素 → 与 DOM 无关的控件描述符 */
  function descriptorFromElement(el) {
    const d = {
      name: el.name || '',
      kind: 'text',
      internal: isInternalControl(el),
      disabled: !!el.disabled,
      fieldsetDisabled: disabledByFieldset(el)
    };
    const tag = el.tagName;
    if (tag === 'TEXTAREA') {
      d.kind = 'textarea';
      d.value = el.value;
    } else if (tag === 'SELECT') {
      d.kind = 'select';
      d.multiple = !!el.multiple;
      d.selected = Array.from(el.options)
        .filter((o) => o.selected)
        .map((o) => o.value);
    } else if (tag === 'BUTTON') {
      d.kind = (el.type || 'submit').toLowerCase();
    } else if (tag === 'INPUT') {
      const t = (el.type || 'text').toLowerCase();
      if (t === 'checkbox' || t === 'radio') {
        d.kind = t;
        d.checked = !!el.checked;
        d.value = el.value;
      } else if (t === 'hidden') {
        d.kind = 'hidden';
        d.value = el.value;
      } else {
        d.kind = TEXT_TYPES.has(t) ? 'text' : t;
        d.value = el.value;
      }
    }
    return d;
  }

  /* 单个描述符 → 0..n 个键值对（多选可能产出多个，含重复值） */
  function entriesFromDescriptor(d) {
    if (!d || !d.name) return [];
    if (d.internal) return [];
    if (d.disabled || d.fieldsetDisabled) return [];
    switch (d.kind) {
      case 'hidden':
      case 'submit':
      case 'button':
      case 'reset':
      case 'image':
      case 'file':
      case 'password':
        return [];
      case 'checkbox':
      case 'radio':
        if (!d.checked) return [];
        return [{ name: d.name, value: d.value === '' ? 'on' : String(d.value) }];
      case 'select': {
        const out = [];
        for (const v of d.selected || []) {
          if (v !== '' && v != null) out.push({ name: d.name, value: String(v) });
        }
        return out;
      }
      default:
        if (d.value === '' || d.value == null) return [];
        return [{ name: d.name, value: String(d.value) }];
    }
  }

  /* 纯函数：按描述符数组顺序收集合法键值对，保留重复项与原始顺序 */
  function collectFromDescriptors(descriptors) {
    const out = [];
    for (const d of descriptors) {
      const pairs = entriesFromDescriptor(d);
      for (const p of pairs) out.push(p);
    }
    return out;
  }

  /* DOM 入口：form.elements 按文档树顺序枚举 */
  function collectReceipt(form) {
    const descriptors = Array.from(form.elements).map(descriptorFromElement);
    return collectFromDescriptors(descriptors);
  }

  function makeClientToken() {
    const g = globalThis.crypto;
    if (g && typeof g.randomUUID === 'function') return 't_' + g.randomUUID();
    return 't_' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 12);
  }

  function buildSubmission(formOrEntries, token) {
    const entries = Array.isArray(formOrEntries)
      ? formOrEntries
      : collectReceipt(formOrEntries);
    return {
      clientToken: token || makeClientToken(),
      entries: entries.map((p) => ({ name: String(p.name), value: String(p.value) }))
    };
  }

  return {
    INTERNAL_PREFIX,
    isInternalControl,
    disabledByFieldset,
    effectiveDisabled,
    descriptorFromElement,
    entriesFromDescriptor,
    collectFromDescriptors,
    collectReceipt,
    makeClientToken,
    buildSubmission
  };
});
