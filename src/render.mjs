// DOM 渲染层：只从最小化公开模型创建节点；全部文字经 textContent 转义。
import { buildLegalList } from './core.mjs';

function renderLevel(nodes, { start, reversed }) {
  const ol = document.createElement('ol');
  if (reversed) ol.reversed = true;
  // 仅作语义/无障碍提示；逐条 li.value 才是法定条号的权威来源。
  ol.start = start;

  for (const node of nodes) {
    const li = document.createElement('li');
    li.value = node.value;
    li.textContent = node.text; // 标记注入在此被按纯文本处理
    if (Array.isArray(node.children) && node.children.length > 0) {
      li.appendChild(renderLevel(node.children, {
        start: node.children[0].value,
        reversed: node.childReversed === true,
      }));
    }
    ol.appendChild(li);
  }
  return ol;
}

export function renderLegalList(container, input) {
  const model = buildLegalList(input);
  container.replaceChildren();

  const meta = document.createElement('p');
  meta.className = 'meta';
  meta.textContent = `共 ${model.total} 条（含内部条目），公开可见 ${model.visibleCount} 条；内部条目不进入本 DOM。`;
  container.appendChild(meta);

  if (model.items.length > 0) {
    container.appendChild(renderLevel(model.items, {
      start: model.start,
      reversed: model.reversed,
    }));
  } else {
    const empty = document.createElement('p');
    empty.className = 'empty';
    empty.textContent = '（无公开条目）';
    container.appendChild(empty);
  }
  return model;
}
