/**
 * app.js — 核验台 UI 接线（浏览器入口 index.html）。
 * 所有数据来自 src/core/sample-data.js 的随题合成样例；不发起任何网络请求。
 */

import { SAMPLE_HTML, PARAGRAPH_SPECS, READINGS, CONTEXTS } from './core/sample-data.js';
import {
  getParagraphs,
  inspectSource,
  runPipeline,
} from './core/exporter.js';
import { RESIDUE_RULES } from './core/editor.js';

const $ = (id) => document.getElementById(id);

const state = {
  sourceRoot: null,
  allPids: [],
  selected: new Set(),
  mode: 'preserve',
  lastRun: null, // { result, report, elapsedMs }
  filter: 'all', // 'all' | 'bad'
  pidFilter: 'all',
  expanded: new Set(['P01']),
};

const RULE_LABELS = {
  'editor-tag': '私人编辑标签元素',
  'editor-data-attr': 'data-editor-* 属性',
  'editor-attr-name': 'editor-* 属性名',
  'html-comment': 'HTML 注释',
  'ed-id': 'ED-NN 编号',
  'editor-id-text': 'editor-id 编号文本',
  'editor-cn-number': '编辑者编号 N',
  'editor-cn-bracket': '【…编辑者…N…】',
};

function toast(message) {
  const el = $('toast');
  el.textContent = message;
  el.classList.add('show');
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => el.classList.remove('show'), 2200);
}

function escapeHtml(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function langTagClass(lang) {
  if (lang === 'zh-Hans') return 'zh-Hans';
  if (lang === 'ar') return 'ar';
  if (lang === 'en') return 'en';
  return 'und';
}

function initSource() {
  const stage = $('source-stage');
  stage.innerHTML = SAMPLE_HTML;
  state.sourceRoot = stage.querySelector('#sample-page');

  const paras = getParagraphs(state.sourceRoot);
  state.allPids = paras.map((p) => p.getAttribute('data-pid'));
  state.selected = new Set(state.allPids);

  // 段落筛选下拉
  const select = $('paragraph-filter');
  for (const spec of PARAGRAPH_SPECS) {
    const opt = document.createElement('option');
    opt.value = spec.pid;
    const c = CONTEXTS[spec.ctx];
    opt.textContent = `${spec.pid} · ${c.label}`;
    select.appendChild(opt);
  }

  // 源页编辑标记清点
  const inv = inspectSource(state.sourceRoot);
  $('editor-inventory').textContent =
    `源页清点：标记元素 ${inv.markerElements} · 编辑属性 ${inv.editorAttrs} · 注释 ${inv.comments} · 残留规则命中 ${inv.residueHits}`;

  // 点击段落切换选择（事件委托；点击编辑标记也视为选择该段）
  stage.addEventListener('click', (ev) => {
    const p = ev.target.closest('p[data-pid]');
    if (!p || !state.sourceRoot.contains(p)) return;
    const pid = p.getAttribute('data-pid');
    if (state.selected.has(pid)) state.selected.delete(pid);
    else state.selected.add(pid);
    syncSelectionClasses();
    updateSelectionInfo();
  });

  $('toggle-editors').addEventListener('change', (ev) => {
    state.sourceRoot.classList.toggle('show-editors', ev.target.checked);
  });
  state.sourceRoot.classList.add('show-editors');

  syncSelectionClasses();
  updateSelectionInfo();
}

function syncSelectionClasses() {
  for (const p of getParagraphs(state.sourceRoot)) {
    p.classList.toggle('selected', state.selected.has(p.getAttribute('data-pid')));
  }
}

function updateSelectionInfo() {
  $('selection-info').innerHTML =
    `已选 <b>${state.selected.size}</b> / ${state.allPids.length} 段（点击原页段落可切换选择）`;
}

function selectedParagraphElements() {
  return getParagraphs(state.sourceRoot).filter((p) => state.selected.has(p.getAttribute('data-pid')));
}

function setStat(id, value, cls = '') {
  const el = $(id);
  el.textContent = value;
  el.className = `v ${cls}`.trim();
}

function renderStats(report, elapsedMs, selectedCount) {
  const t = report.totals;
  setStat('stat-paragraphs', `${t.paragraphs}/${selectedCount}`, report.pass ? 'good' : 'bad');
  $('stat-paragraphs-sub').textContent = `导出段落元素 ${t.exportedParagraphs} 个`;

  setStat('stat-tokens', t.tokens, t.tokens > 0 ? '' : 'warn');
  $('stat-tokens-sub').textContent =
    `zh-Hans ${t.byLang['zh-Hans'] || 0} · en ${t.byLang.en || 0} · ar ${t.byLang.ar || 0} · und ${t.byLang.und || 0}`;

  const langOk = t.langMismatches === 0;
  setStat('stat-lang', `${t.tokens - t.langMismatches}/${t.tokens}`, langOk ? 'good' : 'bad');
  $('stat-lang-sub').textContent = langOk ? '全部词元有效语言一致' : `${t.langMismatches} 个语言不一致`;

  const dirOk = t.dirMismatches === 0;
  setStat('stat-dir', `${t.tokens - t.dirMismatches}/${t.tokens}`, dirOk ? 'good' : 'bad');
  $('stat-dir-sub').textContent = dirOk ? `ltr ${t.byDir.ltr || 0} · rtl ${t.byDir.rtl || 0} 全部一致` : `${t.dirMismatches} 个方向不一致`;

  const readOk = t.readingMismatches === 0 && t.readingMissing === 0;
  setStat('stat-reading', `${t.tokens - t.readingMismatches}/${t.tokens}`, readOk ? 'good' : 'bad');
  $('stat-reading-sub').textContent = t.readingMissing
    ? `${t.readingMissing} 个词元缺读音表条目`
    : '合成读音表全部命中且源/导出一致';

  const resOk = t.residueFindings === 0;
  setStat('stat-residue', resOk ? '0 处' : `${t.residueFindings} 处`, resOk ? 'good' : 'bad');
  $('stat-residue-sub').textContent = resOk ? '8 条残留规则全部未命中' : '发现编辑者残留，见下方扫描';

  setStat('stat-time', `${elapsedMs} ms`, elapsedMs < 1000 ? 'good' : 'warn');
  $('stat-time-sub').textContent = `导出 + 解析 + 逐词核验（${report.mode === 'naive' ? '朴素模式' : '修复模式'}）`;
}

function renderBanner(report) {
  const banner = $('mode-banner');
  banner.classList.remove('show', 'ok', 'bad', 'info');
  if (report.mode === 'naive') {
    if (report.totals.langMismatches || report.totals.dirMismatches) {
      banner.classList.add('show', 'bad');
      banner.innerHTML =
        `⚠️ 朴素导出复现了题面缺陷：<b>${report.totals.langMismatches}</b> 个词元有效语言、` +
        `<b>${report.totals.dirMismatches}</b> 个词元书写方向与原位置不一致（阿拉伯语语境容器丢失）。` +
        `编辑标记虽已清除，但 lang/dir 上下文没有随段落带走。请点击“① 导出修复版并逐词核验”。`;
    } else {
      banner.classList.add('show', 'info');
      banner.textContent = '朴素导出在当前选择下未出现语言/方向差异（可能未选中含语境继承的段落）。';
    }
  } else if (report.pass) {
    banner.classList.add('show', 'ok');
    banner.innerHTML =
      `✅ 修复版导出核验通过：<b>${report.totals.paragraphs}</b> 段、<b>${report.totals.tokens}</b> 个词元的` +
      `有效语言、书写方向、读音全部与原位置一致；编辑者编号残留 <b>0</b>。`;
  } else {
    banner.classList.add('show', 'bad');
    banner.textContent = `核验未通过：语言差异 ${report.totals.langMismatches}、方向差异 ${report.totals.dirMismatches}、文本差异 ${report.totals.textMismatches}、残留 ${report.totals.residueFindings}。`;
  }
}

function renderPreviewAndCode(run) {
  const iframe = $('preview-frame');
  iframe.srcdoc = run.result.documentHtml;
  $('export-code').textContent = run.result.fragmentHtml;
}

function renderParagraphReports(report) {
  const wrap = $('paragraph-reports');
  const pidFilter = state.pidFilter;
  let visibleRows = 0;
  let totalRows = 0;

  const blocks = report.paragraphs.map((p) => {
    const ctxCls = p.expectedCtx.lang === 'ar' ? 'ar' : p.expectedCtx.lang === 'en' ? 'en' : 'zh';
    const badCount = p.mismatches.length;
    const isOpen = state.expanded.has(p.pid);
    const hiddenByPid = pidFilter !== 'all' && pidFilter !== p.pid;
    const hiddenByBad = state.filter === 'bad' && badCount === 0;
    const blockHidden = hiddenByPid || hiddenByBad;

    const rowsHtml = p.checks.map((c) => {
      totalRows += 1;
      const rowHidden = state.filter === 'bad' && c.ok;
      if (!rowHidden && !blockHidden) visibleRows += 1;
      const tokenCls = langTagClass(c.expectedLang);
      const dirCls = c.expectedDir || 'ltr';
      const langCell = c.ok
        ? `<span class="tag-lang ${langTagClass(c.expectedLang)}">${escapeHtml(c.expectedLang)}</span>
           <span class="eq">→</span> <span class="tag-lang ${langTagClass(c.actualLang)}">${escapeHtml(c.actualLang)}</span>`
        : `<span class="tag-lang ${langTagClass(c.expectedLang)}">${escapeHtml(c.expectedLang || '—')}</span>
           <span class="neq">→</span> <span class="tag-lang ${langTagClass(c.actualLang)}">${escapeHtml(c.actualLang || '缺失')}</span>`;
      const dirCell = c.ok
        ? `<span class="tag-dir ${c.expectedDir}">${escapeHtml(c.expectedDir)}</span> <span class="eq">✓</span>`
        : `<span class="tag-dir ${c.expectedDir || '?'}">${escapeHtml(c.expectedDir || '—')}</span>
           <span class="neq">→</span> <span class="tag-dir ${c.actualDir || '?'}">${escapeHtml(c.actualDir || '缺失')}</span>`;
      const readingCell = c.expectedReading
        ? `${escapeHtml(c.expectedReading)}${c.expectedReading !== c.actualReading ? ` <span class="neq">≠ ${escapeHtml(c.actualReading || '—')}</span>` : ''}`
        : '<span style="color:var(--muted)">—</span>';
      return `<tr class="${c.ok ? '' : 'row-bad'}" ${rowHidden ? 'hidden' : ''}>
        <td class="mono" style="color:var(--muted)">${c.index + 1}</td>
        <td><span class="word-token ${tokenCls}">${escapeHtml(c.text)}</span></td>
        <td>${langCell}</td>
        <td>${dirCell}</td>
        <td class="reading">${readingCell}</td>
        <td>${c.ok ? '<span class="eq">✓</span>' : '<span class="neq">✗ 不一致</span>'}</td>
      </tr>`;
    }).join('');

    const statusHtml = badCount === 0 && p.textMatch
      ? '<span class="pr-status ok">✓ 词元/文本全部一致</span>'
      : `<span class="pr-status bad">✗ ${badCount} 词元不一致${p.textMatch ? '' : ' · 文本不一致'}</span>`;

    return `<div class="paragraph-report ${isOpen ? 'open' : ''}" data-pid="${p.pid}" ${blockHidden ? 'hidden' : ''}>
      <div class="pr-head" data-toggle="${p.pid}">
        <span class="pr-pid">${p.pid}</span>
        <span class="pr-ctx ${ctxCls}">${escapeHtml(p.expectedCtx.lang)} · ${escapeHtml(p.expectedCtx.dir)}</span>
        <span class="pr-meta">期望 ${p.expectedCount} 词 / 导出 ${p.actualCount} 词 · 段落文本${p.textMatch ? '一致' : '<b style="color:var(--bad)">不一致</b>'}
          ${p.actualCtx.lang !== p.expectedCtx.lang || p.actualCtx.dir !== p.expectedCtx.dir ? `· 导出语境 ${escapeHtml(p.actualCtx.lang)}/${escapeHtml(p.actualCtx.dir)}` : ''}
        </span>
        ${statusHtml}
        <span class="pr-toggle">${isOpen ? '折叠 ▲' : '展开 ▼'}</span>
      </div>
      <div class="pr-body">
        <table class="word-table">
          <thead><tr><th>#</th><th>词面</th><th>有效语言（源 → 导出）</th><th>书写方向</th><th>读音</th><th>判定</th></tr></thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      </div>
    </div>`;
  }).join('');

  wrap.innerHTML = blocks;
  $('table-count').textContent = `显示 ${visibleRows} / ${totalRows} 个词元行`;
  $('audit-head-hint').textContent =
    `模式：${report.mode === 'naive' ? '朴素导出（负面对照）' : '修复版导出'} · 点击段落标题展开逐词表`;

  // 段落展开/折叠委托
  wrap.querySelectorAll('[data-toggle]').forEach((head) => {
    head.addEventListener('click', () => {
      const pid = head.getAttribute('data-toggle');
      const block = wrap.querySelector(`.paragraph-report[data-pid="${pid}"]`);
      const open = block.classList.toggle('open');
      if (open) state.expanded.add(pid);
      else state.expanded.delete(pid);
      head.querySelector('.pr-toggle').textContent = open ? '折叠 ▲' : '展开 ▼';
    });
  });
}

function renderResidue(report) {
  const grid = $('residue-list');
  const counts = new Map();
  for (const f of report.residue) counts.set(f.rule, (counts.get(f.rule) || 0) + 1);

  const cards = [];
  for (const [rule, label] of RESIDUE_RULES) {
    const n = counts.get(rule) || 0;
    cards.push(`<div class="residue-item ${n === 0 ? 'ok' : 'bad'}">
      <div>${n === 0 ? '✓' : '✗'} ${escapeHtml(label)} <b>${n}</b> 命中</div>
      <code>${escapeHtml(rule)}</code>
    </div>`);
  }
  const total = report.totals.residueFindings;
  cards.unshift(`<div class="residue-item ${total === 0 ? 'ok' : 'bad'}">
    <div>${total === 0 ? '✓ 导出片段零残留' : `✗ 共 ${total} 条残留`}</div>
    <code>scanResidue(fragmentHtml)</code>
  </div>`);
  grid.innerHTML = cards.join('');
}

function run(mode) {
  const selected = selectedParagraphElements();
  if (selected.length === 0) {
    toast('请先至少选择一个段落');
    return;
  }
  state.mode = mode;
  const runResult = runPipeline(state.sourceRoot, selected, READINGS, mode);
  state.lastRun = runResult;
  renderStats(runResult.report, runResult.elapsedMs, selected.length);
  renderBanner(runResult.report);
  renderPreviewAndCode(runResult);
  renderParagraphReports(runResult.report);
  renderResidue(runResult.report);
}

function bindEvents() {
  $('btn-run-fixed').addEventListener('click', () => run('preserve'));
  $('btn-run-naive').addEventListener('click', () => run('naive'));

  $('tab-preview').addEventListener('click', () => switchTab('preview'));
  $('tab-code').addEventListener('click', () => switchTab('code'));

  $('btn-copy').addEventListener('click', async () => {
    if (!state.lastRun) { toast('请先运行导出'); return; }
    const text = state.lastRun.result.fragmentHtml;
    try {
      await navigator.clipboard.writeText(text);
      toast('已复制导出片段 HTML（含 lang/dir 盖写）');
    } catch {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      try { document.execCommand('copy'); toast('已复制导出片段 HTML'); }
      catch { toast('复制失败，请手动选择源码复制'); }
      ta.remove();
    }
  });

  $('btn-download-html').addEventListener('click', () => {
    if (!state.lastRun) { toast('请先运行导出'); return; }
    const blob = new Blob([state.lastRun.result.documentHtml], { type: 'text/html;charset=utf-8' });
    triggerDownload(URL.createObjectURL(blob), `excerpt-${state.mode}-${state.selected.size}paras.html`);
    toast('已下载导出 HTML 文件');
  });

  $('btn-download-json').addEventListener('click', () => {
    if (!state.lastRun) { toast('请先运行导出'); return; }
    const payload = {
      generator: 'multilang-excerpt-verifier (synthetic fixture, localhost only)',
      mode: state.lastRun.report.mode,
      elapsedMs: state.lastRun.elapsedMs,
      totals: state.lastRun.report.totals,
      residue: state.lastRun.report.residue,
      paragraphs: state.lastRun.report.paragraphs.map((p) => ({
        pid: p.pid,
        expectedCtx: p.expectedCtx,
        actualCtx: p.actualCtx,
        textMatch: p.textMatch,
        expectedCount: p.expectedCount,
        actualCount: p.actualCount,
        mismatches: p.mismatches,
      })),
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json;charset=utf-8' });
    triggerDownload(URL.createObjectURL(blob), `verification-report-${state.mode}.json`);
    toast('已下载逐词核验报告 JSON');
  });

  $('btn-select-all').addEventListener('click', () => {
    state.selected = new Set(state.allPids);
    syncSelectionClasses(); updateSelectionInfo();
    toast('已全选 32 段');
  });
  $('btn-select-none').addEventListener('click', () => {
    state.selected.clear();
    syncSelectionClasses(); updateSelectionInfo();
    toast('已清空选择');
  });

  $('filter-all').addEventListener('click', () => setFilter('all'));
  $('filter-bad').addEventListener('click', () => setFilter('bad'));
  $('paragraph-filter').addEventListener('change', (ev) => {
    state.pidFilter = ev.target.value;
    if (state.lastRun) renderParagraphReports(state.lastRun.report);
  });
  $('btn-expand-all').addEventListener('click', () => {
    state.expanded = new Set(state.lastRun ? state.lastRun.report.paragraphs.map((p) => p.pid) : state.allPids);
    if (state.lastRun) renderParagraphReports(state.lastRun.report);
  });
  $('btn-collapse-all').addEventListener('click', () => {
    state.expanded.clear();
    if (state.lastRun) renderParagraphReports(state.lastRun.report);
  });
}

function setFilter(mode) {
  state.filter = mode;
  $('filter-all').classList.toggle('active', mode === 'all');
  $('filter-bad').classList.toggle('active', mode === 'bad');
  if (state.lastRun) renderParagraphReports(state.lastRun.report);
}

function switchTab(name) {
  const preview = name === 'preview';
  $('tab-preview').classList.toggle('active', preview);
  $('tab-code').classList.toggle('active', !preview);
  $('tab-preview').setAttribute('aria-selected', String(preview));
  $('tab-code').setAttribute('aria-selected', String(!preview));
  $('preview-frame').hidden = !preview;
  $('export-code').hidden = preview;
}

function triggerDownload(url, filename) {
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

// 启动：渲染原页 → 绑定事件 → 自动运行修复版全量核验，打开页面即见绿色报告。
initSource();
bindEvents();
run('preserve');
