/**
 * 核验台前端：加载合成样例与预言机 → 同一引擎回放 32 组 → 渲染指标/明细表/预览 →
 * 可选地在真实浏览器 DOM 中校验 dist/public 产物。
 * 纯本地 fetch（同源静态服务），不访问任何外部地址。
 */
import { verifyExport } from './src/verify.js';
import { runBrowserChecks } from './src/browser-checks.js';
import { escapeHtml } from './src/anchor-repair.js';

const $ = (id) => document.getElementById(id);

async function loadJson(path) {
  const res = await fetch(path, { cache: 'no-store' });
  if (!res.ok) throw new Error(`加载 ${path} 失败：HTTP ${res.status}`);
  return res.json();
}

const DOC_LABEL = {
  'dh-handbook': '员工手册',
  'dh-hr': 'HR 制度汇编',
  'dh-it': '信息安全规范',
};

const MATCH_LABEL = {
  'unique-key': '唯一锚点',
  'path-disambiguated': '路径消歧',
  'document-title': '文档标题',
};

function statusBadge(row) {
  const map = {
    linked: ['ok', `链接·${MATCH_LABEL[row.matchedBy] ?? row.matchedBy ?? '解析'}`],
    cut: ['cut', '裁撤·纯文字'],
    unresolved: ['bad', '未解析'],
    ambiguous: ['bad', '歧义'],
    'missing-result': ['bad', '无结果'],
  };
  const [cls, label] = map[row.status] ?? ['bad', row.status];
  return `<span class="badge badge-${cls}">${escapeHtml(label)}</span>`;
}

function renderMetrics(totals) {
  $('m-entries').textContent = totals.entries;
  $('m-linked').textContent = totals.linked;
  $('m-cut').textContent = totals.cut;
  const setZero = (id, value) => {
    const el = $(id);
    el.textContent = value;
    el.parentElement.classList.toggle('is-zero', value === 0);
    el.parentElement.classList.toggle('is-bad', value !== 0);
  };
  setZero('m-misdirected', totals.misdirected);
  setZero('m-broken', totals.brokenClickable);
  setZero('m-residue', totals.internalAddressResidue);
}

function renderTable(report) {
  const tbody = $('replay-tbody');
  tbody.innerHTML = report.rows
    .map((r) => {
      const expected = r.expected?.kind === 'cut'
        ? `裁撤 ${escapeHtml(r.expected.cutSectionId)}`
        : `${escapeHtml(r.expected?.docId ?? '?')} / ${escapeHtml(r.expected?.blockId ?? '?')}`;
      const actual = r.resolvedTarget
        ? `${escapeHtml(r.resolvedTarget.docId)} / ${escapeHtml(r.resolvedTarget.blockId)}`
        : '—';
      const fix = r.publicHref
        ? `<code class="href-cell">${escapeHtml(r.publicHref)}</code>`
        : r.status === 'cut'
          ? '<span class="text-only">仅链接文字（无地址）</span>'
          : '<span class="text-only bad-text">无公开链接</span>';
      const result = r.match
        ? '<span class="result result-ok">✓ 命中</span>'
        : `<span class="result result-bad" title="${escapeHtml(r.mismatchReason ?? '')}">✗ 偏离</span>`;
      const tags = (r.tags ?? [])
        .map((t) => `<span class="tag">${escapeHtml(t)}</span>`)
        .join(' ');
      return `<tr class="row-${r.status} ${r.match ? '' : 'row-mismatch'}">
        <td class="col-no">${r.no}</td>
        <td class="col-text"><div class="toc-text-cell">${escapeHtml(r.text)}</div><div class="tags">${tags}</div></td>
        <td class="col-doc">${escapeHtml(DOC_LABEL[r.groupDocId] ?? r.groupDocId)}</td>
        <td class="col-raw"><code class="raw-href">${escapeHtml(r.rawHref ?? '')}</code></td>
        <td class="col-status">${statusBadge(r)}${(r.status === 'unresolved' || r.status === 'ambiguous') && r.diagnostics.length ? `<div class="diag">${escapeHtml(r.diagnostics.join('；'))}</div>` : ''}</td>
        <td class="col-fix">${fix}</td>
        <td class="col-target"><div class="target-exp">预期 ${expected}</div><div class="target-act">实际 ${actual}</div></td>
        <td class="col-result">${result}</td>
      </tr>`;
    })
    .join('');
}

async function setupFrame() {
  const hint = $('frame-hint');
  const frame = $('public-frame');
  try {
    const res = await fetch('dist/public/index.html', { method: 'HEAD', cache: 'no-store' });
    if (res.ok) {
      frame.hidden = false;
      frame.src = 'dist/public/index.html';
      hint.textContent = '已加载构建产物（同源 iframe）。可在其中点击 26 个目录链接，跨文档锚点均可跳转；6 个裁撤条目为灰色纯文字。';
    } else {
      throw new Error(`HTTP ${res.status}`);
    }
  } catch {
    frame.hidden = true;
    hint.innerHTML = '未找到 <code>dist/public/index.html</code>：请先在工作区根目录执行 <code>npm run build</code>（或 <code>npm run verify</code>），然后刷新本页。回放明细表与三零指标不依赖构建产物，已由内存引擎完成。';
  }
}

function renderDomResults(outcome) {
  const box = $('dom-results');
  const summary = document.createElement('div');
  summary.className = `dom-summary ${outcome.failed === 0 ? 'pass' : 'fail'}`;
  summary.textContent = outcome.failed === 0
    ? `REAL_DOM_CHECKS_PASSED（${outcome.passed}/${outcome.passed} 项真实 DOM 核验通过）`
    : `REAL_DOM_CHECKS_FAILED（${outcome.passed} 通过 / ${outcome.failed} 失败）`;
  const list = document.createElement('div');
  list.className = 'dom-cases';
  for (const r of outcome.results) {
    const row = document.createElement('div');
    row.className = `dom-case ${r.ok ? 'ok' : 'fail'}`;
    row.innerHTML = `<span class="dom-icon">${r.ok ? '✓' : '✗'}</span><div><strong>${escapeHtml(r.name)}</strong><div class="dom-detail">${escapeHtml(r.detail)}</div></div>`;
    list.appendChild(row);
  }
  box.replaceChildren(summary, list);
}

async function run() {
  const banner = $('load-banner');
  banner.hidden = true;
  const tbody = $('replay-tbody');
  tbody.innerHTML = '<tr><td colspan="8" class="loading">正在回放 32 组目录项…</td></tr>';
  try {
    const [bundle, expectationsDoc] = await Promise.all([
      loadJson('data/sample-export.json'),
      loadJson('test/expectations.json'),
    ]);
    const report = verifyExport(bundle, expectationsDoc.expectations);
    renderMetrics(report.totals);
    renderTable(report);

    const marker = $('workbench-marker');
    marker.hidden = false;
    marker.dataset.entries = String(report.totals.entries);
    marker.dataset.misdirected = String(report.totals.misdirected);
    marker.dataset.broken = String(report.totals.brokenClickable);
    marker.dataset.residue = String(report.totals.internalAddressResidue);
    marker.textContent = `WORKBENCH_REPLAY_OK entries=${report.totals.entries} linked=${report.totals.linked} cut=${report.totals.cut} misdirected=${report.totals.misdirected} broken=${report.totals.brokenClickable} residue=${report.totals.internalAddressResidue}`;

    await setupFrame();
    return { bundle, expectations: expectationsDoc.expectations };
  } catch (err) {
    banner.hidden = false;
    banner.textContent = `加载或回放失败：${err?.message ?? err}。请通过本地静态服务打开本页（例如 npm run serve），不要使用 file:// 直接打开。`;
    tbody.innerHTML = `<tr><td colspan="8" class="loading">回放未完成：${escapeHtml(err?.message ?? String(err))}</td></tr>`;
    throw err;
  }
}

$('rerun').addEventListener('click', () => {
  $('dom-results').replaceChildren();
  run().catch(() => {});
});

$('run-dom').addEventListener('click', async (ev) => {
  const btn = ev.currentTarget;
  btn.disabled = true;
  btn.textContent = '正在执行 DOM 核验…';
  const box = $('dom-results');
  box.innerHTML = '<div class="dom-summary">正在拉取 dist/public 产物并用 DOMParser/getElementById 校验…</div>';
  try {
    const [bundle, expectationsDoc] = await Promise.all([
      loadJson('data/sample-export.json'),
      loadJson('test/expectations.json'),
    ]);
    const outcome = await runBrowserChecks({ bundle, expectations: expectationsDoc.expectations, publicBase: 'dist/public/' });
    renderDomResults(outcome);
  } catch (err) {
    box.innerHTML = '';
    const row = document.createElement('div');
    row.className = 'dom-summary fail';
    row.textContent = `DOM 核验未能运行：${err?.message ?? err}（请先 npm run build 并通过 HTTP 打开）`;
    box.appendChild(row);
  } finally {
    btn.disabled = false;
    btn.textContent = '在本页执行真实 DOM 核验';
  }
});

run().catch(() => {});
