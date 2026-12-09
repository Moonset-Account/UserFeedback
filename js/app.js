// 编辑页交互：加载底稿 -> 获准替换为公开校样 -> 构建并下载只读公开片段。
import {
  BOX_COUNT,
  INTERNAL_DRAFTS,
  INTERNAL_MARKERS,
  APPROVED_TEXTS,
} from './proof-data.js';
import {
  buildPublicFragment,
  normalizeNewlines,
  utf8ByteLength,
} from './fragment.js';

const editorGrid = document.getElementById('editor-grid');
const statusEl = document.getElementById('status');
const sizeEl = document.getElementById('size-line');
const sourceEl = document.getElementById('fragment-source');
const previewFrame = document.getElementById('preview-frame');
const loadApprovedBtn = document.getElementById('load-approved');
const downloadBtn = document.getElementById('download-fragment');
const openBtn = document.getElementById('open-fragment');
const resetBtn = document.getElementById('reset-drafts');

const boxes = [];

function renderEditor(initialValues) {
  editorGrid.textContent = '';
  boxes.length = 0;
  initialValues.forEach((value, index) => {
    const wrap = document.createElement('div');
    wrap.className = 'box-wrap';
    const label = document.createElement('label');
    label.setAttribute('for', `box-${index + 1}`);
    label.textContent = `批注框 ${index + 1} / ${BOX_COUNT}`;
    const area = document.createElement('textarea');
    area.id = `box-${index + 1}`;
    area.rows = 5;
    area.value = value; // 仅设置当前值；导出时重新读取，绝不克隆节点源码。
    wrap.append(label, area);
    editorGrid.append(wrap);
    boxes.push(area);
  });
}

function currentValues() {
  // 提前做换行规范化，保证屏上文字与序列化文字的换行语义一致。
  return boxes.map((area) => normalizeNewlines(area.value));
}

function findInternalMarkers(fragment) {
  return INTERNAL_MARKERS.filter((marker) => fragment.includes(marker));
}

function setStatus(message, ok) {
  statusEl.textContent = message;
  statusEl.className = ok ? 'status ok' : 'status bad';
}

function refreshFragment() {
  const values = currentValues();
  const fragment = buildPublicFragment(values);
  const leaked = findInternalMarkers(fragment);
  const bytes = utf8ByteLength(fragment);
  window.__lastFragment = fragment; // 供浏览器测试直接读取。
  sourceEl.value = fragment;
  sizeEl.textContent =
    `UTF-8 体积：${bytes} 字节（24 框上限 1274）`;
  if (leaked.length > 0) {
    setStatus(`片段仍含底稿标记：${leaked.join(' / ')}`, false);
  } else {
    setStatus('片段中未检出任何底稿标记', true);
  }
  return fragment;
}

function fragmentBlobUrl(fragment) {
  const blob = new Blob([fragment], { type: 'text/html;charset=utf-8' });
  return URL.createObjectURL(blob);
}

loadApprovedBtn.addEventListener('click', () => {
  boxes.forEach((area, i) => {
    area.value = APPROVED_TEXTS[i];
  });
  refreshFragment();
});

downloadBtn.addEventListener('click', () => {
  const fragment = refreshFragment();
  const url = fragmentBlobUrl(fragment);
  const a = document.createElement('a');
  a.href = url;
  a.download = 'public-excerpt.html';
  a.rel = 'noopener';
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
});

openBtn.addEventListener('click', () => {
  const fragment = refreshFragment();
  const url = fragmentBlobUrl(fragment);
  previewFrame.src = url;
});

resetBtn.addEventListener('click', () => {
  renderEditor(INTERNAL_DRAFTS);
  refreshFragment();
});

editorGrid.addEventListener('input', () => refreshFragment());

renderEditor(INTERNAL_DRAFTS);
refreshFragment();
