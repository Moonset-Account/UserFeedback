import { createPreview } from './preview.js';
import { WIDTHS } from './data.js';

const previewEl = document.getElementById('preview');
const hostEl = document.getElementById('measure-host');
const btnWide = document.getElementById('btn-wide');
const btnNarrow = document.getElementById('btn-narrow');
const statLayouts = document.getElementById('stat-layouts');
const statPages = document.getElementById('stat-pages');
const statInvariants = document.getElementById('stat-invariants');

const preview = createPreview(previewEl, hostEl);

function updateStats(run) {
  statLayouts.textContent = String(run.layoutCount);
  statPages.textContent = String(run.result.pages.length);
  statInvariants.textContent = run.invariantErrors.length === 0 ? '通过' : `失败(${run.invariantErrors.length})`;
  statInvariants.style.color = run.invariantErrors.length === 0 ? '#15803d' : '#b91c1c';
}

function setActive(widthIndex) {
  btnWide.classList.toggle('active', widthIndex === 0);
  btnNarrow.classList.toggle('active', widthIndex === 1);
}

// 初始：标准版宽（第 1 次测量布局）
updateStats(preview.initial());

btnWide.addEventListener('click', () => {
  const run = preview.switchWidth(0);
  setActive(0);
  updateStats(run);
});

btnNarrow.addEventListener('click', () => {
  const run = preview.switchWidth(1);
  setActive(1);
  updateStats(run);
});

// 供自动化测试读取。
window.__preview = preview;
window.__WIDTHS = WIDTHS;
