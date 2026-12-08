/*
 * renderer.js — 浏览器 DOM 层：解析原始 HTML 片段、调用纯逻辑核心、渲染公开预览。
 * 依赖全局 document，仅在浏览器中加载。
 */
import { mergeFragments } from './merger.js';

/**
 * 用 <template> 惰性解析一份原始片段 HTML，抽取：
 *  - 字段（input/select/textarea，含 label 文本）
 *  - 公开辅助说明（.help-note，按 data-order 保留先后）
 *  - 私有备注（.private-note / [data-private]）——仅计数后随合并被丢弃
 *
 * 解析阶段即把私有节点从惰性片段中移除，保证它们不会被任何后续路径渲染。
 * @param {{id:string, html:string}} raw
 */
export function parseFragment(raw) {
  const tpl = document.createElement('template');
  tpl.innerHTML = raw.html; // template 内容是惰性的，脚本不会执行

  const privateNodes = tpl.content.querySelectorAll('[data-private], .private-note');
  const privateNotes = Array.from(privateNodes).map((el) => ({ text: el.textContent.trim() }));
  privateNodes.forEach((el) => el.parentNode.removeChild(el));

  const controls = tpl.content.querySelectorAll('input, select, textarea');
  const fields = Array.from(controls).map((control) => {
    const label = tpl.content.querySelector(`label[for="${CSSescape(control.id)}"]`);
    return {
      id: control.id,
      name: control.getAttribute('name') || control.id,
      type: control.tagName.toLowerCase() === 'input' ? control.type : control.tagName.toLowerCase(),
      label: label ? label.textContent.trim() : control.id,
      required: control.hasAttribute('required')
    };
  });

  const helpNotes = Array.from(tpl.content.querySelectorAll('.help-note'))
    .map((el) => ({
      order: Number(el.getAttribute('data-order')) || 0,
      text: el.textContent.trim()
    }))
    .sort((a, b) => a.order - b.order);

  return {
    id: raw.id,
    fields,
    helpNotes,
    privateNotes
  };
}

function CSSescape(value) {
  // 本地合成 id 均为简单字符；兜底转义引号反斜杠，保证选择器不被打断。
  return String(value).replace(/["\\]/g, '\\$&');
}

/**
 * 安全合并并渲染到容器。只渲染当前页；非当前页节点直接脱离文档，
 * 因此标签关联不可能串到邻页。
 * @returns {object} 合并结果（含剥离计数、唯一 id 清单等，供页面核验展示）
 */
export function renderMergedPreview(container, rawFragments, { pageSize = 15, activePage = 0 } = {}) {
  const descriptors = rawFragments.map(parseFragment);
  const merged = mergeFragments(descriptors, { pageSize });

  container.innerHTML = '';
  const page = merged.pages.find((p) => p.pageIndex === activePage) || merged.pages[0];
  if (!page) {
    container.textContent = '没有可渲染的片段';
    return merged;
  }

  const form = document.createElement('form');
  form.className = 'merged-form';
  form.noValidate = true;

  page.fragments.forEach((frag) => {
    const section = document.createElement('section');
    section.className = 'fragment';
    section.dataset.fragment = frag.fragmentId;

    const heading = document.createElement('h3');
    heading.textContent = `${frag.fragmentId}（公开预览）`;
    section.appendChild(heading);

    frag.fields.forEach((field) => {
      const row = document.createElement('div');
      row.className = 'row';

      const label = document.createElement('label');
      label.setAttribute('for', field.id);
      label.textContent = field.label;

      const input = document.createElement('input');
      input.id = field.id;
      input.name = field.name;
      input.type = field.type === 'number' ? 'number' : 'text';
      if (field.required) input.required = true;
      // aria-describedby 指向重写后的辅助说明 id
      const describedBy = frag.helpNotes
        .map((_, i) => `${field.id}-help-${i + 1}`)
        .join(' ');
      input.setAttribute('aria-describedby', describedBy);

      row.appendChild(label);
      row.appendChild(input);

      // 辅助说明严格按合并后顺序（order 升序）输出，id 同样作用域化
      frag.helpNotes.forEach((note, i) => {
        const p = document.createElement('p');
        p.className = 'help-note';
        p.id = `${field.id}-help-${i + 1}`;
        p.dataset.order = String(note.order);
        p.textContent = note.text;
        row.appendChild(p);
      });

      section.appendChild(row);
    });

    form.appendChild(section);
  });

  container.appendChild(form);
  return merged;
}

/**
 * 问题复现：把原始片段 HTML 不经处理直接拼进同一文档。
 * 多个 id="q" 共存，<label for="q"> 全部指向文档中第一个 q ——
 * 点击后半页标签，焦点跳到前一份表单。
 */
export function renderNaiveMerge(container, rawFragments) {
  container.innerHTML = '';
  const wrap = document.createElement('div');
  wrap.className = 'naive-merge';
  rawFragments.forEach((raw) => {
    wrap.insertAdjacentHTML('beforeend', raw.html);
  });
  // 复现版同样移除私有备注，避免演示页本身泄露数据。
  wrap.querySelectorAll('[data-private], .private-note').forEach((el) => el.remove());
  container.appendChild(wrap);
}
