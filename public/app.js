/*
 * 浏览器入口：只做本地计算与展示。
 * 安全约束：
 *  - 被遮文字从不写入 DOM，只显示“遮蔽文本节点”的计数。
 *  - 所有文本走 textContent，绝不使用 innerHTML 拼接用户输入。
 *  - 不发任何网络请求；不加载外部字体/脚本。
 */
import {
  parseXml,
  project,
  summarizeProjection,
  deliverToAnotherDocument,
  XmlError,
  LEVEL,
} from './core.js';
import { SAMPLES } from './samples.js';

const $ = (id) => document.getElementById(id);

const els = {
  source: $('source'),
  run: $('btn-run'),
  sample: $('btn-sample'),
  boundary: $('btn-boundary'),
  deliver: $('btn-deliver'),
  error: $('error-box'),
  empty: $('empty-state'),
  list: $('paragraph-list'),
  stats: $('stats'),
  statParagraphs: $('stat-paragraphs'),
  statChars: $('stat-chars'),
  statHidden: $('stat-hidden'),
  statWarnings: $('stat-warnings'),
  warnings: $('warnings-box'),
  warningList: $('warning-list'),
  delivery: $('delivery-box'),
  checklist: $('check-list'),
  transcript: $('transcript'),
  payload: $('payload'),
};

const state = {
  projection: null,
  delivered: false,
};

function showError(message) {
  els.error.textContent = message;
  els.error.hidden = false;
}

function clearError() {
  els.error.textContent = '';
  els.error.hidden = true;
}

function clearResults() {
  els.list.replaceChildren();
  els.warningList.replaceChildren();
  els.checklist.replaceChildren();
  els.transcript.textContent = '';
  els.payload.textContent = '';
  els.stats.hidden = true;
  els.warnings.hidden = true;
  els.delivery.hidden = true;
  els.empty.hidden = false;
  els.deliver.disabled = true;
  state.projection = null;
  state.delivered = false;
}

function renderParagraphs(projection) {
  const fragment = document.createDocumentFragment();
  for (const paragraph of projection.paragraphs) {
    const li = document.createElement('li');
    li.dataset.source = `源 ${paragraph.sourceId}`;
    // 只用 textContent，公开文字原样呈现为纯文本。
    li.textContent = paragraph.text;
    fragment.append(li);
  }
  els.list.replaceChildren(fragment);
  els.empty.hidden = projection.paragraphs.length > 0;
}

function renderStats(projection) {
  const summary = summarizeProjection(projection);
  els.statParagraphs.textContent = String(summary.paragraphCount);
  els.statChars.textContent = String(summary.characterCount);
  els.statHidden.textContent = String(summary.hiddenTextNodes);
  els.statWarnings.textContent = String(projection.warnings.length);
  els.stats.hidden = false;
}

function renderWarnings(projection) {
  els.warningList.replaceChildren();
  if (projection.warnings.length === 0) {
    els.warnings.hidden = true;
    return;
  }
  const fragment = document.createDocumentFragment();
  for (const warning of projection.warnings) {
    const li = document.createElement('li');
    li.dataset.level = warning.level;
    const location = warning.line ? `L${warning.line}:${warning.column} ` : '';
    li.textContent = `${location}${warning.message}`;
    fragment.append(li);
  }
  els.warningList.append(fragment);
  els.warnings.hidden = false;
}

function run() {
  clearError();
  clearResults();
  try {
    const { root } = parseXml(els.source.value);
    const projection = project(root, { defaultLevel: LEVEL.INTERNAL });
    state.projection = projection;
    renderParagraphs(projection);
    renderStats(projection);
    renderWarnings(projection);
    els.deliver.disabled = false;
  } catch (error) {
    if (error instanceof XmlError) {
      showError(`无法解析（${error.code}）：${error.message}`);
    } else {
      showError(`处理失败：${error?.message ?? String(error)}`);
    }
  }
}

function deliver() {
  if (!state.projection) return;
  clearError();
  try {
    const result = deliverToAnotherDocument(state.projection, {
      meta: { source: '本机公开稿' },
    });
    const checks = [
      ['段落节点数等于公开段落数', result.checks.paragraphCountOk, `${result.receivedCount} / ${result.expectedCount}`],
      ['段落顺序与原文一致', result.checks.orderOk, ''],
      ['全文逐字符一致', result.checks.textOk, ''],
      ['源段落标识对齐', result.checks.sourceIdsOk, ''],
    ];
    const fragment = document.createDocumentFragment();
    for (const [label, ok, extra] of checks) {
      const li = document.createElement('li');
      li.dataset.ok = String(ok);
      li.textContent = `${ok ? '✔' : '✘'} ${label}${extra ? `（${extra}）` : ''}`;
      fragment.append(li);
    }
    const overall = document.createElement('li');
    overall.dataset.ok = String(result.passed);
    overall.textContent = result.passed ? '✔ 接收方重构通过' : '✘ 接收方核对失败';
    fragment.append(overall);
    els.checklist.replaceChildren(fragment);
    els.transcript.textContent = result.transcript.join('\n');
    els.payload.textContent = result.payload;
    els.delivery.hidden = false;
    state.delivered = result.passed;
    els.deliver.disabled = false;
  } catch (error) {
    showError(`发往另一文档失败：${error?.message ?? String(error)}`);
  }
}

function loadSample(key) {
  const sample = SAMPLES[key];
  if (!sample) return;
  els.source.value = sample.source;
  run();
  els.source.focus();
  els.source.setSelectionRange(0, 0);
}

els.run.addEventListener('click', run);
els.deliver.addEventListener('click', deliver);
els.sample.addEventListener('click', () => loadSample('spec'));
els.boundary.addEventListener('click', () => loadSample('boundary'));

// 初始内容：随题样例，但不自动运行，避免误解为已提交。
els.source.value = SAMPLES.spec.source;
els.deliver.disabled = true;

// 供自动化测试读取的只读钩子（不暴露被遮内容）。
window.__annotationApp = Object.freeze({
  run,
  deliver,
  loadSample,
  getProjection: () => state.projection,
});
