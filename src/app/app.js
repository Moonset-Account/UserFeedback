// Browser controller for the legend merge workbench.
// All heavy logic lives in the shared core modules (also exercised by Node
// tests); this file only loads synthetic datasets, runs the pipeline, renders
// results and handles local downloads.

import { createLegendSet, createBoundarySet, createBuggyExport } from '../core/synthetic-fixtures.js';
import { mergeLegendFragments } from '../core/legend-merge.js';
import { verifyExportAgainstFragments, auditPrivatePaintRemoval } from '../core/verify-export.js';
import { runBrowserChecks } from './browser-checks.js';

const DATASET_FACTORIES = {
  'legends-32': () => createLegendSet(32),
  'legends-45': () => createLegendSet(45),
  boundary: () => createBoundarySet(),
  'perf-500': () => createLegendSet(500),
};

const $ = (id) => document.getElementById(id);

const state = {
  key: 'legends-32',
  dataset: null,
  merge: null,
  verification: null,
  audit: null,
};

function setBanner(message, kind = 'info') {
  const banner = $('statusBanner');
  banner.textContent = message;
  banner.className = `banner show ${kind}`;
}

async function loadDataset(key) {
  // Prefer the generated JSON files served over HTTP; fall back to the same
  // deterministic factory in memory (so the page works before `npm run generate`).
  try {
    const res = await fetch(`./data/${key}.json`, { cache: 'no-store' });
    if (res.ok) {
      const data = await res.json();
      if (data && Array.isArray(data.fragments)) return { ...data, source: 'data/' + key + '.json' };
    }
  } catch {
    // file:// or server without the generated assets -> factory fallback
  }
  const built = DATASET_FACTORIES[key]?.();
  if (!built) throw new Error(`Unknown dataset ${key}`);
  return { ...built, source: 'synthetic factory (in-memory)' };
}

function renderCheckItems(container, items) {
  container.innerHTML = '';
  for (const item of items) {
    const li = document.createElement('li');
    const mark = document.createElement('span');
    mark.className = `check-mark ${item.ok ? 'pass' : 'fail'}`;
    mark.textContent = item.ok ? '✓' : '✗';
    const body = document.createElement('div');
    const name = document.createElement('div');
    name.textContent = item.name;
    body.appendChild(name);
    if (item.detail !== undefined && item.detail !== null && item.detail !== '') {
      const detail = document.createElement('div');
      detail.className = 'detail';
      detail.textContent = typeof item.detail === 'string' ? item.detail : JSON.stringify(item.detail);
      body.appendChild(detail);
    }
    li.append(mark, body);
    container.appendChild(li);
  }
}

function swatchGradient(stops) {
  if (!stops || stops.length === 0) return 'linear-gradient(135deg,#cbd5e1,#94a3b8)';
  const parts = stops.map((s) => {
    const offset = Number.parseFloat(s.offset ?? '0');
    const pos = Number.isFinite(offset) ? `${Math.round(offset * 100)}%` : '0%';
    return `${s.color} ${pos}`;
  });
  return `linear-gradient(135deg, ${parts.join(', ')})`;
}

function statusTag(status) {
  const map = {
    ok: ['ok', '核验通过'],
    'broken-reference': ['bad', '悬空引用'],
    'no-paint-reference': ['muted', '无颜料引用'],
    'no-references': ['muted', '无引用'],
  };
  const [cls, text] = map[status] ?? ['warn', status];
  return `<span class="tag ${cls}">${text}</span>`;
}

function renderMetrics() {
  const { merge, verification, audit } = state;
  const t = merge.totals;
  $('metricFragments').textContent = t.fragmentCount;
  $('metricReferenced').textContent = t.legendsWithResolvedReferences;
  const defsEl = $('metricDefs');
  defsEl.textContent = t.publicDefinitionCount;
  defsEl.className = `value ${t.invariantDefinitionBound ? 'good' : 'bad'}`;
  $('metricRemoved').textContent = t.removedPrivateDefinitionCount;

  const cross = verification.totals.crossColorLegendCount;
  const crossEl = $('metricCross');
  crossEl.textContent = cross;
  crossEl.className = `value ${cross === 0 ? 'good' : 'bad'}`;

  const unexpected = verification.checks.filter(
    (c) => !c.ok && c.detail?.sourceTarget !== 'ink-missing',
  );
  const statusEl = $('metricStatus');
  const hint = $('metricStatusHint');
  if (unexpected.length > 0) {
    statusEl.textContent = '有失败';
    statusEl.className = 'value bad';
    hint.textContent = `${unexpected.length} 个引用核对未通过`;
  } else if (t.brokenReferenceCount > 0) {
    statusEl.textContent = '含边界';
    statusEl.className = 'value warn';
    hint.textContent = `${t.brokenReferenceCount} 处已知悬空引用（已报告）`;
  } else if (audit.ok) {
    statusEl.textContent = '全部通过';
    statusEl.className = 'value good';
    hint.textContent = '落点颜色与最小化审计均通过';
  } else {
    statusEl.textContent = '审计异常';
    statusEl.className = 'value bad';
    hint.textContent = '私有颜料审计未通过';
  }
}

function renderAuditList() {
  const { verification, audit } = state;
  const items = [];
  items.push({
    name: `独立重新解析导出 SVG：${verification.parseErrors.length === 0 ? '无解析错误' : verification.parseErrors.join('；')}`,
    ok: verification.parseErrors.length === 0,
  });
  items.push({
    name: `文档内重复 id 数量：${verification.totals.duplicateIdCount}（朴素故障样例为 2 组重复名）`,
    ok: verification.totals.duplicateIdCount === 0,
    detail: verification.totals.duplicateIds.length ? verification.totals.duplicateIds.join(', ') : '所有 id 唯一',
  });
  items.push({
    name: `引用落点核对：${verification.totals.matchedReferenceChecks}/${verification.totals.totalReferenceChecks} 颜色一致`,
    ok: verification.totals.failedReferenceChecks === 0 || state.key === 'boundary',
    detail: `串色图例 ${verification.totals.crossColorLegendCount}；未解析本地引用 ${verification.totals.unresolvedReferenceCount}`,
  });
  for (const c of audit.checks) items.push({ name: c.name, ok: c.ok, detail: c.detail ? JSON.stringify(c.detail) : undefined });
  renderCheckItems($('checkList'), items);

  const defList = $('defList');
  defList.innerHTML = '';
  const ids = state.merge.legends.flatMap((l) => l.keptDefinitions.map((d) => d.newId));
  for (const id of ids) {
    const chip = document.createElement('span');
    chip.className = 'def-chip';
    chip.textContent = `#${id}`;
    defList.appendChild(chip);
  }
  if (ids.length === 0) defList.innerHTML = '<span class="tag muted">（无公开颜料定义）</span>';
}

function renderPreview() {
  const preview = $('preview');
  preview.innerHTML = state.merge.svg;
  preview.classList.remove('preview-empty');
  const kb = (new Blob([state.merge.svg]).size / 1024).toFixed(1);
  const l = state.merge.layout;
  $('previewMeta').innerHTML =
    `<span>viewBox <code>0 0 ${l.width} ${l.height}</code></span>` +
    `<span>网格 <code>${l.columns} 列 × ${l.rows} 行</code></span>` +
    `<span>序列化大小 <code>${kb} KiB</code></span>` +
    `<span>数据集来源 <code>${state.dataset.source ?? 'factory'}</code></span>`;
}

function renderTable() {
  const tbody = $('legendTableBody');
  tbody.innerHTML = '';
  const { verification, merge, dataset } = state;

  for (const legend of verification.legends) {
    const sourceFragment = dataset.fragments[legend.index] ?? {};
    const mergeLegend = merge.legends[legend.index];
    const checks = legend.referenceChecks;
    const okCount = checks.filter((c) => c.colorOk && c.landingOk).length;
    const colorCell = checks.length === 0
      ? '<span class="tag muted">无颜料引用</span>'
      : `<span class="tag ${legend.allMatch ? 'ok' : 'warn'}">${okCount}/${checks.length} 落点一致</span>`;

    const stops = sourceFragment.expectedInkStops ?? [];
    const primary = sourceFragment.expectedInkColor ?? (stops[0]?.color ?? null);
    const swatch = primary
      ? `<span class="swatch"><span class="chip" style="background:${swatchGradient(stops)}"></span><code>${primary}</code></span>`
      : '<span class="tag muted">无 ink 颜料</span>';

    const landingIds = (mergeLegend?.keptDefinitions ?? [])
      .map((d) => `<span class="landing-id">#${d.newId}</span>`)
      .join('<br>') || '<span class="tag muted">已裁剪/无</span>';

    const removed = mergeLegend?.removedPrivateDefinitions?.length ?? 0;
    const privateCell = removed > 0
      ? `<span class="tag ok">已裁剪 ×${removed}</span>`
      : '<span class="tag muted">无私有</span>';

    const tr = document.createElement('tr');
    tr.style.cursor = 'pointer';
    tr.title = '点击在预览中定位该图例分组';
    tr.innerHTML =
      `<td class="num">${String(legend.index + 1).padStart(2, '0')}</td>` +
      `<td><strong>${legend.title ?? legend.id ?? `图例 ${legend.index + 1}`}</strong><br><code style="font-size:11.5px;color:var(--muted)">${legend.id ?? ''}</code></td>` +
      `<td>${swatch}</td>` +
      `<td>${landingIds}</td>` +
      `<td>${colorCell}</td>` +
      `<td>${privateCell}</td>` +
      `<td>${statusTag(mergeLegend?.status ?? 'ok')}</td>`;
    tr.addEventListener('click', () => {
      const group = $('preview').querySelector(`g[data-legend-index="${legend.index}"]`);
      if (group) group.scrollIntoView({ behavior: 'smooth', block: 'center' });
    });
    tbody.appendChild(tr);
  }
}

function renderAll() {
  renderMetrics();
  renderAuditList();
  renderPreview();
  renderTable();
}

async function runCurrent() {
  const key = $('datasetSelect').value;
  state.key = key;
  $('runBtn').disabled = true;
  setBanner(`正在加载并合并数据集「${key}」…`, 'info');
  try {
    const dataset = await loadDataset(key);
    state.dataset = dataset;
    state.merge = mergeLegendFragments(dataset.fragments, { name: `merged-${dataset.name ?? key}` });
    state.verification = verifyExportAgainstFragments(state.merge.svg, dataset.fragments, { mode: 'merged' });
    state.audit = auditPrivatePaintRemoval(state.merge.svg, state.merge);
    renderAll();

    const t = state.merge.totals;
    if (state.verification.ok && state.audit.ok) {
      setBanner(
        `核验通过：${t.fragmentCount} 个片段 → ${t.publicDefinitionCount} 个唯一公开颜料定义（≤ ${t.legendsWithResolvedReferences} 个有引用图例），` +
        `移除 ${t.removedPrivateDefinitionCount} 个私有颜料，${t.resolvedReferences}/${t.totalPublicReferences} 个落点颜色保持原色。`,
        'ok',
      );
    } else if (t.brokenReferenceCount > 0) {
      setBanner(
        `合并完成，但含 ${t.brokenReferenceCount} 处边界悬空引用（已在表中标红并原样保留）；其余 ${t.resolvedReferences} 个落点颜色全部一致，私有颜料已最小化。`,
        'warn',
      );
    } else {
      setBanner('核验发现未通过项，请查看审计列表与表格。', 'bad');
    }
  } catch (err) {
    console.error(err);
    setBanner(`合并/核验失败：${err?.message ?? err}`, 'bad');
  } finally {
    $('runBtn').disabled = false;
  }
}

function downloadText(filename, text, mime) {
  const blob = new Blob([text], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}

function downloadSvg() {
  if (!state.merge) return;
  const key = state.dataset?.name ?? state.key;
  downloadText(`merged-${key}.svg`, state.merge.svg, 'image/svg+xml;charset=utf-8');
  setBanner(`已触发下载 merged-${key}.svg（${(new Blob([state.merge.svg]).size / 1024).toFixed(1)} KiB，仅含被公开图形引用的颜料）。`, 'ok');
}

function downloadReport() {
  if (!state.merge) return;
  const report = {
    generatedAt: new Date().toISOString(),
    tool: 'legend-ink-merge-workbench',
    dataset: { key: state.key, name: state.dataset?.name, description: state.dataset?.description, source: state.dataset?.source },
    totals: state.merge.totals,
    verification: {
      ok: state.verification.ok,
      parseErrors: state.verification.parseErrors,
      totals: state.verification.totals,
      legends: state.verification.legends.map((l) => ({
        index: l.index, id: l.id, title: l.title, allMatch: l.allMatch,
        referenceChecks: l.referenceChecks.map((c) => ({
          attr: c.attr, elementTag: c.elementTag, sourceTarget: c.sourceTarget, exportTarget: c.exportTarget,
          landingId: c.landingId, colorOk: c.colorOk, landingOk: c.landingOk, ok: c.ok,
          expectedStops: c.expectedStops, actualStops: c.actualStops,
        })),
      })),
    },
    minimizationAudit: { ok: state.audit.ok, removedCount: state.audit.removedCount, leakedCount: state.audit.leakedCount, checks: state.audit.checks },
    mergeLegends: state.merge.legends,
    diagnostics: state.merge.diagnostics,
  };
  downloadText(`verification-${state.key}.json`, `${JSON.stringify(report, null, 2)}\n`, 'application/json;charset=utf-8');
  setBanner('已触发下载核验报告 JSON（含逐落点期望/实际停点颜色）。', 'ok');
}

async function loadBuggySample() {
  setBanner('正在载入题面故障样例（朴素拼接的 32 份导出）…', 'info');
  let buggySvg = null;
  try {
    const res = await fetch('./samples/buggy-export-32.svg', { cache: 'no-store' });
    if (res.ok) buggySvg = await res.text();
  } catch {
    // fall through to factory
  }
  const set32 = await loadDataset('legends-32');
  if (!buggySvg) buggySvg = createBuggyExport(set32);

  const v = verifyExportAgainstFragments(buggySvg, set32.fragments, { mode: 'legacy' });
  $('buggyPanel').hidden = false;
  $('buggyPreview').innerHTML = buggySvg;
  $('buggyDefs').textContent = v.totals.paintDefinitionCount;
  $('buggyExcess').textContent = v.totals.paintDefinitionCount - set32.fragments.length;
  $('buggyCross').textContent = v.totals.crossColorLegendCount;
  $('buggyMatched').textContent = `${v.totals.matchedReferenceChecks}/${v.totals.totalReferenceChecks}`;

  const findings = [
    { name: `故障导出包含 ${v.totals.paintDefinitionCount} 个颜料定义（32 个重复 id="ink" + 32 个 id="ink-private"）`, ok: false },
    { name: `实际只需 ${set32.fragments.length} 个独立颜色定义，多出 ${v.totals.paintDefinitionCount - set32.fragments.length} 个（= 每份 1 个私有颜料）`, ok: false },
    { name: `重复 id 被浏览器按首定义解析：${v.totals.crossColorLegendCount} 个图例串色，仅第 1 份的 2 个落点颜色正确`, ok: false,
      detail: `正确落点 ${v.totals.matchedReferenceChecks}/${v.totals.totalReferenceChecks}` },
    { name: '修复方式：按片段命名空间化 id（f<i>-ink）、重写全部 url(#) 落点、按可达性裁剪未引用私有颜料', ok: true },
  ];
  renderCheckItems($('buggyCheckList'), findings);
  $('buggyPanel').scrollIntoView({ behavior: 'smooth', block: 'start' });
  setBanner('已复现题面两处症状：色块串色（31 个图例错色）与定义多出 32 个。点击「用正确管线修复并下载」查看修复结果。', 'bad');
}

async function runBrowserTests() {
  const btn = $('runBrowserTestsBtn');
  const summary = $('browserTestSummary');
  const container = $('browserTestResults');
  btn.disabled = true;
  summary.textContent = '正在运行浏览器测试（含原生 DOMParser 落点解析与 500 片段性能）…';
  summary.className = 'test-summary';
  container.innerHTML = '';
  try {
    const report = await runBrowserChecks();
    summary.textContent = `${report.passed}/${report.total} 项通过，${report.failed} 项失败`;
    summary.className = `test-summary ${report.failed === 0 ? 'pass' : 'fail'}`;
    container.innerHTML = '';
    for (const r of report.results) {
      const row = document.createElement('div');
      row.className = `test-row ${r.ok ? 'pass' : 'fail'}`;
      const mark = document.createElement('span');
      mark.className = 'test-mark';
      mark.textContent = r.ok ? '✓' : '✗';
      const name = document.createElement('span');
      name.className = 'test-name';
      name.textContent = r.name;
      const detail = document.createElement('span');
      detail.className = 'test-detail';
      detail.textContent = r.detail ?? '';
      row.append(mark, name, detail);
      container.appendChild(row);
    }
  } catch (err) {
    summary.textContent = `测试运行异常：${err?.message ?? err}`;
    summary.className = 'test-summary fail';
  } finally {
    btn.disabled = false;
  }
}

function init() {
  $('runBtn').addEventListener('click', runCurrent);
  $('datasetSelect').addEventListener('change', runCurrent);
  $('downloadSvgBtn').addEventListener('click', downloadSvg);
  $('downloadReportBtn').addEventListener('click', downloadReport);
  $('loadBuggyBtn').addEventListener('click', loadBuggySample);
  $('fixBuggyBtn').addEventListener('click', async () => {
    $('datasetSelect').value = 'legends-32';
    await runCurrent();
    $('previewFrame').scrollIntoView({ behavior: 'smooth', block: 'start' });
  });
  $('runBrowserTestsBtn').addEventListener('click', runBrowserTests);
  // First paint with the headline 32-legend case.
  runCurrent();
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init);
} else {
  init();
}
