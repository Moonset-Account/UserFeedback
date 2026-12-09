// app.js — 屏幕稿渲染 + 导出/打印 + 打印前后外发字节核验面板
// 纯本地模块：只加载同目录合成数据，不发起任何网络请求。

import {
  DOCUMENT_MODEL,
  ANNOTATIONS,
  INTERNAL_SUPPLEMENT,
  collectPrivateSourceText,
} from './data.js';
import { scanOutboundBytes } from './markers.js';
import {
  buildPublicPrintHtml,
  runPrintByteChecks,
  escapeHtml,
  renderInlineRuns,
} from './export-core.js';

const $ = (selector) => document.querySelector(selector);

const state = {
  exportHtml: null,
  lastReport: null,
  auditLog: [],
};

// ---------- 渲染：正文（强调与顺序原样） ----------

function renderBody() {
  const body = $('#doc-body');
  const paragraphsHtml = DOCUMENT_MODEL.bodyParagraphs
    .map((p) => `<p class="body-paragraph" data-paragraph-id="${escapeHtml(p.id)}">${renderInlineRuns(p.runs)}</p>`)
    .join('');
  const signaturesHtml = DOCUMENT_MODEL.bodySignatures
    .map((s) => `<p class="body-sign-line" data-approved-signature="${escapeHtml(s.name)}">${escapeHtml(s.line)}</p>`)
    .join('');
  body.innerHTML = `
    ${paragraphsHtml}
    <section class="body-signatures" aria-label="正文已批准署名">
      <h3 class="block-heading">正文署名（已批准，原样保留）</h3>
      ${signaturesHtml}
    </section>
  `;
}

// ---------- 渲染：内部补充区（隐藏区） ----------

function renderInternalSupplement() {
  const supp = INTERNAL_SUPPLEMENT;
  const markersHtml = supp.markers
    .map((m) => `<code class="private-marker-token">${escapeHtml(m)}</code>`)
    .join('<br>');
  $('#internal-supplement-body').innerHTML = `
    <p class="internal-paragraph">${escapeHtml(supp.paragraphs[0])}</p>
    <p class="internal-paragraph">${escapeHtml(supp.paragraphs[1])}</p>
    <p class="internal-paragraph">${escapeHtml(supp.paragraphs[2])}</p>
    <div class="internal-markers" aria-label="内部私密标记样例">${markersHtml}</div>
    <p class="internal-note">${escapeHtml(supp.note)}</p>
  `;
  $('#internal-supplement').querySelector('h2').textContent = supp.heading;
}

// ---------- 渲染：45 组批注（屏幕全量；内部组带标记并打 data-internal-group） ----------

function renderAnnotations() {
  const list = $('#annotation-list');
  list.innerHTML = ANNOTATIONS.map((group) => {
    const internal = group.status === 'internal';
    const badge = internal
      ? '<span class="badge badge-internal">内部审阅 · 不公开</span>'
      : '<span class="badge badge-approved">已批准 · 可公开</span>';
    const markerBlock = internal
      ? `<div class="annotation-private"><span class="private-label">私密标记（屏幕源数据）：</span><code class="private-marker-token">${escapeHtml(group.privateMarker)}</code></div>`
      : '';
    return `
      <li class="annotation-card ${internal ? 'is-internal' : 'is-approved'}"
          data-annotation-group
          data-annotation-id="${escapeHtml(group.id)}"
          data-status="${escapeHtml(group.status)}"
          ${internal ? 'data-internal-group="true"' : ''}>
        <div class="annotation-head">
          <span class="annotation-id">${escapeHtml(group.id)}</span>
          ${badge}
          <span class="annotation-anchor">${escapeHtml(group.anchor)}</span>
        </div>
        <p class="annotation-body">${escapeHtml(group.body)}</p>
        ${markerBlock}
        <p class="annotation-sign">
          <span class="sig-name">署名：${escapeHtml(group.signature)}</span>
          <span class="sig-role">（${escapeHtml(group.authorRole)}）</span>
          <span class="sig-date">${escapeHtml(group.signedAt)}</span>
        </p>
      </li>`;
  }).join('');

  const approvedCount = ANNOTATIONS.filter((g) => g.status === 'approved').length;
  const internalCount = ANNOTATIONS.length - approvedCount;
  $('#annotation-heading-count').textContent = `${ANNOTATIONS.length} 组`;
  $('#stat-groups').textContent = String(ANNOTATIONS.length);
  $('#stat-approved').textContent = String(approvedCount);
  $('#stat-internal').textContent = String(internalCount);

  // 屏幕源侧标记基数（模型层；index.html 模板/注释另有 2 个，由 Python/浏览器测试核验）。
  const sourceScan = scanOutboundBytes(collectPrivateSourceText(DOCUMENT_MODEL));
  $('#stat-source-markers').textContent = String(sourceScan.markerCount);
}

// ---------- 核验面板 ----------

function setCheckRow(phaseId, report, phaseLabel) {
  const row = $(`#${phaseId}`);
  if (!row) return;
  row.querySelector('[data-cell="bytes"]').textContent = `${report.byteLength} B`;
  row.querySelector('[data-cell="markers"]').textContent = String(report.labelCount);
  const statusCell = row.querySelector('[data-cell="status"]');
  statusCell.textContent = report.clean ? '通过 · 0 处' : '未通过';
  statusCell.className = `cell-status ${report.clean ? 'ok' : 'bad'}`;
  row.querySelector('[data-cell="time"]').textContent = new Date().toLocaleTimeString('zh-CN', { hour12: false });
  state.auditLog.push({ phase: phaseLabel, at: new Date().toISOString(), ...report });
}

function renderSummary(pass, extra) {
  const summary = $('#verify-summary');
  summary.className = `verify-summary ${pass ? 'ok' : 'bad'}`;
  summary.textContent = pass
    ? `核验通过：打印前与打印后两个检查点的外发字节中，“私密标记”出现次数均为 0。${extra ?? ''}`
    : `核验失败：外发字节中仍检出私密内容，已阻止分发。${extra ?? ''}`;
}

function showExportPreview(html) {
  const pre = $('#export-preview');
  if (pre) pre.textContent = html;
}

// ---------- 导出动作 ----------

function buildExportBytes() {
  // 唯一构建入口；buildPublicPrintHtml 内部已做 fail-closed 扫描。
  const html = buildPublicPrintHtml(DOCUMENT_MODEL);
  state.exportHtml = html;
  showExportPreview(html);
  return html;
}

function downloadExport(html) {
  const blob = new Blob([html], { type: 'text/html;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = 'public-print.html';
  anchor.rel = 'noopener';
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}

function handleExport() {
  try {
    const html = buildExportBytes();
    const report = scanOutboundBytes(html);
    state.lastReport = report;
    setCheckRow('check-before', report, '导出构建后 · 打印前');
    // 导出动作本身不触发打印；“打印后”一行在点击打印时更新。这里先把后检查点置为待打印。
    const afterRow = $('#check-after');
    afterRow.querySelector('[data-cell="status"]').textContent = '待打印';
    afterRow.querySelector('[data-cell="status"]').className = 'cell-status pending';
    renderSummary(report.clean, '可点击「打印公开稿」执行打印前后双检查。');
    downloadExport(html);
    return { ok: true, report };
  } catch (error) {
    renderSummary(false, `构建/导出被守卫中止：${error.message}`);
    return { ok: false, error: String(error && error.message || error) };
  }
}

// ---------- 打印动作：用净化后的公开 HTML 作为隐藏 iframe 文档打印 ----------

function getPrintFrame() {
  let frame = $('#print-frame');
  if (!frame) {
    frame = document.createElement('iframe');
    frame.id = 'print-frame';
    frame.title = '公开打印稿';
    frame.setAttribute('aria-hidden', 'true');
    document.body.appendChild(frame);
  }
  return frame;
}

function loadFrameHtml(frame, html) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('打印帧加载超时')), 8000);
    frame.addEventListener('load', () => {
      clearTimeout(timer);
      resolve();
    }, { once: true });
    frame.srcdoc = html;
  });
}

async function handlePrint() {
  let html = state.exportHtml;
  if (!html) {
    try {
      html = buildExportBytes();
    } catch (error) {
      renderSummary(false, `打印中止：${error.message}`);
      return { ok: false, error: String(error && error.message || error) };
    }
  }

  const frame = getPrintFrame();
  try {
    await loadFrameHtml(frame, html);
  } catch (error) {
    renderSummary(false, `打印帧加载失败：${error.message}`);
    return { ok: false, error: error.message };
  }

  const frameWindow = frame.contentWindow;
  // 真实浏览器中 beforeprint/afterprint 会在打印对话框生命周期触发；记录事件用于审计。
  if (frameWindow) {
    frameWindow.addEventListener('beforeprint', () => {
      state.auditLog.push({ phase: '浏览器事件 beforeprint', at: new Date().toISOString() });
    });
    frameWindow.addEventListener('afterprint', () => {
      state.auditLog.push({ phase: '浏览器事件 afterprint', at: new Date().toISOString() });
    });
  }

  // 核心流程：打印前扫描 → 触发打印 → 打印后再次扫描同一份外发字节。
  const result = runPrintByteChecks(html, {
    printTrigger: () => {
      if (!frameWindow || typeof frameWindow.print !== 'function') {
        throw new Error('当前环境不支持 iframe 打印');
      }
      frameWindow.focus();
      frameWindow.print();
      return 'print-called';
    },
  });

  setCheckRow('check-before', result.before, '打印前检查');
  setCheckRow('check-after', result.after, '打印后检查');
  renderSummary(result.pass, result.printError ? `打印通道提示：${result.printError}` : '');

  return { ok: result.pass, result };
}

// ---------- 初始化与测试 API ----------

function init() {
  $('#doc-title').textContent = DOCUMENT_MODEL.meta.screenTitle;
  $('#doc-meta').textContent = `${DOCUMENT_MODEL.meta.owner} · 文档编号 ${DOCUMENT_MODEL.meta.docId} · 更新于 ${DOCUMENT_MODEL.meta.updatedAt}`;
  renderBody();
  renderInternalSupplement();
  renderAnnotations();

  $('#btn-export').addEventListener('click', handleExport);
  $('#btn-print').addEventListener('click', () => {
    handlePrint().catch((error) => renderSummary(false, `打印流程异常：${error.message}`));
  });

  // 页面加载后静默构建一次外发字节并完成“打印前”检查，让核验面板打开即有基线。
  try {
    const html = buildExportBytes();
    const report = scanOutboundBytes(html);
    setCheckRow('check-before', report, '页面加载基线 · 打印前');
    renderSummary(report.clean, '基线检查通过；点击导出会下载 public-print.html，点击打印执行前后双检查。');
  } catch (error) {
    renderSummary(false, `基线构建失败：${error.message}`);
  }

  // 供 tests/browser-tests.html 与控制台核验使用（只读 API）。
  window.FeedbackStudioAPI = {
    version: '1.0.0',
    model: DOCUMENT_MODEL,
    buildExportHtml: () => buildPublicPrintHtml(DOCUMENT_MODEL),
    scanBytes: scanOutboundBytes,
    runPrintChecks: (printTrigger) => runPrintByteChecks(state.exportHtml ?? buildExportBytes(), { printTrigger }),
    handleExport,
    handlePrint,
    getAuditLog: () => state.auditLog.slice(),
  };
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init, { once: true });
} else {
  init();
}
