/*
 * app.js — 演示页交互：场景切换、分页、状态核验展示。
 */
import { RAW_32, RAW_45 } from './fixtures.js';
import { renderMergedPreview, renderNaiveMerge } from './renderer.js';

const preview = document.getElementById('preview');
const statusList = document.getElementById('statusList');
const pager = document.getElementById('pager');
const pageIndicator = document.getElementById('pageIndicator');
const prevBtn = document.getElementById('prevPage');
const nextBtn = document.getElementById('nextPage');
const tabs = document.querySelectorAll('.tab');

const PAGE_SIZE = 15;
const state = { scene: 'safe32', page: 0, lastMerged: null };

function setStatus(entries) {
  statusList.innerHTML = '';
  entries.forEach(([term, detail]) => {
    const dt = document.createElement('dt');
    dt.textContent = term;
    const dd = document.createElement('dd');
    dd.textContent = detail;
    statusList.append(dt, dd);
  });
}

function renderSafe(rawFragments) {
  const t0 = performance.now();
  const merged = renderMergedPreview(preview, rawFragments, {
    pageSize: PAGE_SIZE,
    activePage: state.page
  });
  const elapsed = (performance.now() - t0).toFixed(2);
  state.lastMerged = merged;

  const page = merged.pages.find((p) => p.pageIndex === state.page);
  const uniqueIds = new Set(merged.allControlIds).size;
  const uniqueNames = new Set(merged.allControlNames).size;

  setStatus([
    ['片段总数', String(merged.totalFragments)],
    ['公开控件 id 唯一数', `${uniqueIds} / ${merged.allControlIds.length}`],
    ['公开控件 name 唯一数', `${uniqueNames} / ${merged.allControlNames.length}`],
    ['剥离的私有备注', `${merged.droppedPrivateNotes} 条（DOM 中不可见）`],
    ['当前页片段', page ? page.fragments.map((f) => f.fragmentId).join('、') : '—'],
    ['渲染耗时', `${elapsed} ms`]
  ]);

  pager.hidden = merged.pages.length <= 1;
  pageIndicator.textContent = `第 ${state.page + 1} / ${merged.pages.length} 页`;
  prevBtn.disabled = state.page === 0;
  nextBtn.disabled = state.page === merged.pages.length - 1;
}

function renderNaive() {
  pager.hidden = true;
  const t0 = performance.now();
  renderNaiveMerge(preview, RAW_32.slice(0, 4));
  const elapsed = (performance.now() - t0).toFixed(2);

  const duplicateQ = preview.querySelectorAll('input#q').length;
  setStatus([
    ['场景', '原样拼接（未做作用域化）'],
    ['重复 id="q" 数量', String(duplicateQ)],
    ['问题', '点击任意 <label for="q">，焦点总是跳到文档中第一个 q（前一份表单）'],
    ['渲染耗时', `${elapsed} ms`]
  ]);
}

function render() {
  if (state.scene === 'naive') {
    renderNaive();
  } else {
    renderSafe(state.scene === 'safe32' ? RAW_32 : RAW_45);
  }
}

tabs.forEach((tab) => {
  tab.addEventListener('click', () => {
    tabs.forEach((t) => t.classList.toggle('active', t === tab));
    state.scene = tab.dataset.scene;
    state.page = 0;
    render();
  });
});

prevBtn.addEventListener('click', () => {
  if (state.page > 0) {
    state.page -= 1;
    render();
  }
});

nextBtn.addEventListener('click', () => {
  const max = state.lastMerged ? state.lastMerged.pages.length - 1 : 0;
  if (state.page < max) {
    state.page += 1;
    render();
  }
});

render();
