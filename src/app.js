// src/app.js
// 浏览器工作台逻辑：选择合成样例与读法 -> 导出 -> iframe 真实渲染 ->
// 运行与测试页同源的核验 -> 展示逐式关联表与源码 -> 下载/打开/复制。

import { allSamples } from './samples.js';
import { exportExcerpt, findForbiddenTokens } from './exporter.js';
import { checkExport, checkLiveDocument, renderCheckList } from './verify.js';
import { escapeText } from './xml-lite.js';
import { INTERNAL_MARKER_TOKENS } from './samples.js';

const samples = allSamples();
const state = {
  sampleId: 'mixed-24',
  mode: 'typographic',
  result: null,
  pureReport: null,
  liveReport: null,
  genId: 0,
  blobUrl: null,
};

const $ = (id) => document.getElementById(id);

function toast(message) {
  const node = $('toast');
  node.textContent = message;
  node.classList.add('show');
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => node.classList.remove('show'), 2200);
}

function buildSamplePicker() {
  const list = $('sampleList');
  for (const sample of samples) {
    const label = document.createElement('label');
    label.className = 'sample-option';
    const radio = document.createElement('input');
    radio.type = 'radio';
    radio.name = 'sample';
    radio.value = sample.id;
    radio.checked = sample.id === state.sampleId;
    radio.addEventListener('change', () => {
      state.sampleId = sample.id;
      generate();
    });

    const body = document.createElement('div');
    const title = document.createElement('div');
    title.className = 'so-title';
    title.textContent = sample.label;
    const meta = document.createElement('div');
    meta.className = 'so-meta';
    const distinctTyp = new Set(sample.records.map((r) => r.typ)).size;
    const distinctPlain = new Set(sample.records.map((r) => r.plain)).size;
    meta.textContent = `${sample.records.length} 式 · 排版读法 ${distinctTyp} 种 / 纯文本读法 ${distinctPlain} 种 · 每式含内部校勘备注`;
    body.append(title, meta);

    const tag = document.createElement('span');
    tag.className = 'so-tag';
    tag.textContent = sample.capDescriptions ? `说明≤${sample.capDescriptions}` : '边界/回归';

    label.append(radio, body, tag);
    list.appendChild(label);
  }
}

function currentSample() {
  return samples.find((s) => s.id === state.sampleId) || samples[0];
}

function capFor(sample, mode) {
  if (Number.isFinite(sample.capDescriptions)) return sample.capDescriptions;
  return new Set(sample.records.map((r) => (mode === 'plain' ? r.plain : r.typ))).size;
}

function renderVerdict() {
  const banner = $('verdict');
  const pure = state.pureReport;
  const live = state.liveReport;
  if (!pure) {
    banner.className = 'verdict';
    banner.textContent = '正在生成…';
    return;
  }
  if (!live) {
    banner.className = `verdict ${pure.allPass ? 'pass' : 'fail'}`;
    banner.innerHTML = '';
    const strong = document.createElement('span');
    strong.textContent = pure.allPass ? '结构/源码核验已通过，等待浏览器真实排版核验…' : '结构/源码核验存在失败项';
    const detail = document.createElement('span');
    detail.className = 'verdict-detail';
    detail.textContent = `结构 ${pure.passed}/${pure.total}`;
    banner.append(strong, detail);
    return;
  }
  const ok = pure.allPass && live.allPass;
  banner.className = `verdict ${ok ? 'pass' : 'fail'}`;
  banner.innerHTML = '';
  const strong = document.createElement('span');
  strong.textContent = ok
    ? `✓ 全部核验通过：所选读法逐式正确关联，内部校勘字样 0 命中，说明 ${state.result.descriptions.length} 份（上限 ${capFor(currentSample(), state.mode)}）`
    : '✗ 核验发现失败项，请查看下方明细';
  const detail = document.createElement('span');
  detail.className = 'verdict-detail';
  detail.textContent = `结构 ${pure.passed}/${pure.total} · 浏览器 DOM/排版 ${live.passed}/${live.total} · ${state.result.stats.formulaCount} 式`;
  banner.append(strong, detail);
}

function renderTable(liveDoc) {
  const tbody = $('linkTableBody');
  tbody.replaceChildren();
  const descById = new Map(state.result.descriptions.map((d) => [d.id, d]));
  state.result.formulas.forEach((f, i) => {
    const tr = document.createElement('tr');

    const tdIndex = document.createElement('td');
    tdIndex.className = 'mono';
    tdIndex.textContent = String(i + 1);

    const tdId = document.createElement('td');
    tdId.className = 'mono';
    tdId.textContent = f.id;

    const tdFrac = document.createElement('td');
    tdFrac.className = 'frac-cell';
    tdFrac.innerHTML = `<math aria-hidden="true"><mfrac><mn>${escapeText(f.num)}</mn><mn>${escapeText(f.den)}</mn></mfrac></math>`;

    const tdReading = document.createElement('td');
    tdReading.textContent = f.reading || '（缺失）';

    const tdIdRef = document.createElement('td');
    tdIdRef.className = 'mono';
    tdIdRef.textContent = f.descriptionId || '—';

    const tdStatus = document.createElement('td');
    const pill = document.createElement('span');
    pill.className = 'pill ' + (f.reading ? 'ok' : 'bad');
    if (liveDoc) {
      const math = liveDoc.querySelector(`math.pex-frac[data-formula-id="${CSS.escape(f.id)}"]`);
      const ref = math?.getAttribute('aria-describedby');
      const target = ref ? liveDoc.getElementById(ref) : null;
      const actual = target ? target.textContent.replace(/\s+/g, ' ').trim() : null;
      const ok = ref === f.descriptionId && actual === f.reading;
      pill.className = `pill ${ok ? 'ok' : 'bad'}`;
      pill.textContent = ok ? `✓ 解析为「${actual}」` : `✗ ref=${ref || '∅'} actual=「${actual ?? '∅'}」`;
    } else {
      pill.textContent = f.reading ? '等待渲染…' : '无说明';
    }
    tdStatus.appendChild(pill);

    tr.append(tdIndex, tdId, tdFrac, tdReading, tdIdRef, tdStatus);
    tbody.appendChild(tr);
  });
}

function updateSourcePanel() {
  const result = state.result;
  $('sourceView').textContent = result.documentHtml;
  $('sourceStats').textContent =
    `公式 ${result.stats.formulaCount} 式 · 共享说明 ${result.stats.descriptionCount} 份 · 源码 ${result.stats.documentBytes} 字节 · 模式 ${result.modeLabel}`;
  const hits = findForbiddenTokens(result.documentHtml, INTERNAL_MARKER_TOKENS);
  const badge = $('leakBadge');
  if (hits.length === 0) {
    badge.textContent = '内部标记扫描：0 命中 ✓';
    badge.className = 'badge local';
  } else {
    badge.textContent = `内部标记命中：${hits.join('、')} ✗`;
    badge.className = 'badge';
    badge.style.color = 'var(--fail)';
    badge.style.borderColor = '#f0a9a4';
    badge.style.background = 'var(--fail-soft)';
  }
}

function generate() {
  const sample = currentSample();
  state.mode = document.querySelector('input[name="mode"]:checked').value;
  const genId = ++state.genId;
  state.liveReport = null;

  const result = exportExcerpt(sample.xml, { mode: state.mode, sampleId: sample.id });
  state.result = result;

  const pure = checkExport(result, {
    records: sample.records,
    mode: state.mode,
    maxDescriptions: capFor(sample, state.mode),
  });
  state.pureReport = pure;
  renderCheckList($('structureChecks'), pure, { title: `结构 / 源码 ${pure.passed}/${pure.total}` });
  $('structureSummary').textContent = `结构与源码核验：${pure.passed}/${pure.total} 通过`;
  $('structureSummary').dataset.allPass = String(pure.allPass);

  updateSourcePanel();
  renderTable(null);
  renderVerdict();

  const iframe = $('previewFrame');
  const onLoad = () => {
    if (genId !== state.genId) return; // 已有更新的一次生成
    try {
      const live = checkLiveDocument(iframe.contentDocument, result, {
        maxDescriptions: capFor(sample, state.mode),
      });
      state.liveReport = live;
      renderCheckList($('liveChecks'), live, { title: `浏览器 DOM / 排版 ${live.passed}/${live.total}` });
      $('liveSummary').textContent = `真实浏览器 DOM / 排版核验：${live.passed}/${live.total} 通过`;
      $('liveSummary').dataset.allPass = String(live.allPass);
      renderTable(iframe.contentDocument);
    } catch (err) {
      state.liveReport = { checks: [{ id: 'live-error', label: '浏览器核验执行异常', pass: false, detail: String(err && err.stack || err) }], passed: 0, total: 1, allPass: false };
      $('liveChecks').textContent = String(err && err.stack || err);
      $('liveSummary').textContent = '浏览器核验异常';
      $('liveSummary').dataset.allPass = 'false';
    }
    renderVerdict();
  };
  iframe.addEventListener('load', onLoad, { once: true });
  iframe.srcdoc = result.documentHtml;
}

function downloadCurrent() {
  if (!state.result) return;
  const sample = currentSample();
  const blob = new Blob([state.result.documentHtml], { type: 'text/html;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `excerpt-${sample.id}-${state.mode}.html`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
  toast('已生成下载文件（含真实 MathML 与共享说明）');
}

function openCurrent() {
  if (!state.result) return;
  if (state.blobUrl) URL.revokeObjectURL(state.blobUrl);
  const blob = new Blob([state.result.documentHtml], { type: 'text/html;charset=utf-8' });
  state.blobUrl = URL.createObjectURL(blob);
  window.open(state.blobUrl, '_blank', 'noopener');
}

async function copySource() {
  if (!state.result) return;
  const text = state.result.documentHtml;
  try {
    await navigator.clipboard.writeText(text);
    toast('导出源码已复制到剪贴板');
  } catch {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand('copy'); toast('导出源码已复制'); }
    catch { toast('复制失败，请手动选择源码区复制'); }
    ta.remove();
  }
}

function init() {
  buildSamplePicker();
  document.querySelectorAll('input[name="mode"]').forEach((radio) => {
    radio.addEventListener('change', generate);
  });
  $('btnDownload').addEventListener('click', downloadCurrent);
  $('btnOpen').addEventListener('click', openCurrent);
  $('btnCopy').addEventListener('click', copySource);
  generate();
}

init();
