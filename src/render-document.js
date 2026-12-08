// src/render-document.js
// 把 src/core.js 的 FLOW 描述符渲染成真实 DOM 合成文档。
// 主入口 index.html 与浏览器自测页 tests/browser.html 共用本渲染器，
// 保证“被核验的真实布局”与 Node 侧布局预言来自同一份描述符与像素常量。

import { FLOW, HEADINGS, LAYOUT, COLLAPSE_HEADER_ID, titleOf } from './core.js';

const PARA_LABELS = [
  '合成正文块 · 固定高度占位',
  '合成段落 · 仅用于几何排布',
  '合成数据行 · 无真实信息',
  '合成说明文字 · 本地输入',
];

function skeletonLines() {
  const lines = [];
  for (let i = 0; i < 3; i += 1) {
    const bar = document.createElement('span');
    bar.className = 'skeleton-bar';
    bar.style.width = `${[92, 78, 60][i]}%`;
    lines.push(bar);
  }
  return lines;
}

function buildPara(item, index) {
  const div = document.createElement('div');
  div.className = 'doc-para';
  div.style.height = `${item.h || LAYOUT.paraHeight}px`;
  const tag = document.createElement('span');
  tag.className = 'para-tag';
  tag.textContent = `${PARA_LABELS[index % PARA_LABELS.length]} · ${item.h || LAYOUT.paraHeight}px`;
  div.appendChild(tag);
  skeletonLines().forEach((b) => div.appendChild(b));
  return div;
}

function buildCollapseBody(item) {
  const body = document.createElement('div');
  body.className = 'collapse-body';
  body.id = 'collapse-body';
  body.setAttribute('aria-hidden', 'false');
  body.style.height = `${item.h}px`;

  for (let i = 1; i <= 5; i += 1) {
    const row = document.createElement('div');
    row.className = 'record-row';
    const dot = document.createElement('span');
    dot.className = 'record-dot';
    const text = document.createElement('span');
    text.className = 'record-text';
    text.textContent = `合成折叠记录 #${String(i).padStart(2, '0')} · 2026-12-09 · 仅用于几何核验`;
    const meta = document.createElement('span');
    meta.className = 'record-meta';
    meta.textContent = `row-${i}`;
    row.appendChild(dot);
    row.appendChild(text);
    row.appendChild(meta);
    body.appendChild(row);
  }
  return body;
}

function buildHeading(heading, { tie = false } = {}) {
  const h2 = document.createElement('h2');
  h2.className = `doc-heading${tie ? ' tie-heading' : ''}${heading.id === COLLAPSE_HEADER_ID ? ' collapse-header' : ''}`;
  h2.dataset.headingId = heading.id;
  h2.dataset.order = String(heading.order);
  h2.style.height = `${tie ? LAYOUT.tieRowHeight : LAYOUT.headingHeight}px`;
  h2.style.margin = '0';

  if (heading.id === COLLAPSE_HEADER_ID) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'collapse-toggle';
    btn.setAttribute('aria-expanded', 'true');
    btn.setAttribute('aria-controls', 'collapse-body');
    const caret = document.createElement('span');
    caret.className = 'collapse-caret';
    caret.setAttribute('aria-hidden', 'true');
    caret.textContent = '▾';
    const label = document.createElement('span');
    label.className = 'heading-text';
    label.textContent = heading.title;
    const hint = document.createElement('span');
    hint.className = 'toggle-hint';
    hint.dataset.role = 'toggle-hint';
    hint.textContent = '收起折叠区';
    btn.appendChild(caret);
    btn.appendChild(label);
    btn.appendChild(hint);
    h2.appendChild(btn);
  } else {
    const span = document.createElement('span');
    span.className = 'heading-text';
    span.textContent = heading.title;
    h2.appendChild(span);
  }
  return h2;
}

/**
 * 在滚动容器 scroller 内渲染合成文档。
 * @param {HTMLElement} scroller 滚动容器（.doc-scroll）
 * @param {{onToggle?:(collapsed:boolean)=>void}} [options]
 * @returns {{scroller:HTMLElement, content:HTMLElement, toggleButton:HTMLButtonElement,
 *           setCollapsed:(c:boolean)=>void, toggle:()=>boolean, isCollapsed:()=>boolean,
 *           headingEl:(id:string)=>HTMLElement}}
 */
export function renderDocument(scroller, options = {}) {
  scroller.classList.add('doc-scroll');
  scroller.dataset.collapsed = 'false';
  scroller.innerHTML = '';

  const content = document.createElement('div');
  content.className = 'doc-content';
  content.style.paddingTop = `${LAYOUT.paddingTop}px`;
  content.style.paddingBottom = `${LAYOUT.paddingBottom}px`;
  content.style.paddingLeft = `${LAYOUT.paddingX}px`;
  content.style.paddingRight = `${LAYOUT.paddingX}px`;
  content.style.display = 'flex';
  content.style.flexDirection = 'column';
  content.style.gap = `${LAYOUT.gap}px`;

  const headingByid = new Map(HEADINGS.map((h) => [h.id, h]));
  let paraIndex = 0;
  let toggleButton = null;

  for (const item of FLOW) {
    if (item.t === 'h') {
      const h = buildHeading(headingByid.get(item.id));
      if (item.id === COLLAPSE_HEADER_ID) toggleButton = h.querySelector('.collapse-toggle');
      content.appendChild(h);
    } else if (item.t === 'tie') {
      const row = document.createElement('div');
      row.className = 'tie-row';
      row.style.height = `${LAYOUT.tieRowHeight}px`;
      row.style.display = 'flex';
      row.style.flexDirection = 'row';
      row.style.alignItems = 'flex-start';
      row.style.gap = '24px';
      for (const id of item.ids) {
        row.appendChild(buildHeading(headingByid.get(id), { tie: true }));
      }
      content.appendChild(row);
    } else if (item.t === 'p') {
      content.appendChild(buildPara(item, paraIndex += 1));
    } else if (item.t === 'collapse') {
      content.appendChild(buildCollapseBody(item));
    }
  }

  scroller.appendChild(content);

  const setCollapsed = (collapsed) => {
    scroller.dataset.collapsed = collapsed ? 'true' : 'false';
    if (toggleButton) {
      toggleButton.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
      const hint = toggleButton.querySelector('[data-role="toggle-hint"]');
      if (hint) hint.textContent = collapsed ? '展开折叠区' : '收起折叠区';
      const caret = toggleButton.querySelector('.collapse-caret');
      if (caret) caret.textContent = collapsed ? '▸' : '▾';
    }
    const body = content.querySelector('#collapse-body');
    if (body) body.setAttribute('aria-hidden', collapsed ? 'true' : 'false');
  };

  const toggle = () => {
    const next = scroller.dataset.collapsed !== 'true';
    setCollapsed(next);
    if (typeof options.onToggle === 'function') options.onToggle(next);
    return next;
  };

  if (toggleButton) {
    toggleButton.addEventListener('click', () => toggle());
  }

  return {
    scroller,
    content,
    toggleButton,
    setCollapsed,
    toggle,
    isCollapsed: () => scroller.dataset.collapsed === 'true',
    headingEl: (id) => content.querySelector(`[data-heading-id="${id}"]`),
    titleOf,
  };
}
