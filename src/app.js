// src/app.js
// 浏览器入口控制：只调用本地模块，所有数据均为 synthetic.js 的合成产物。

import { reviewTicket } from './core.js';
import { auditResponse } from './auditor.js';
import { reviewTicketLegacy } from './legacy.js';
import { buildDataset } from './synthetic.js';

const dataset = buildDataset();
const ticketSelect = document.getElementById('ticket-select');
const radiusInput = document.getElementById('radius');
const runBtn = document.getElementById('run');
const legacyToggle = document.getElementById('legacy-toggle');
const auditPanel = document.getElementById('audit-panel');
const statsPanel = document.getElementById('stats-panel');
const hitsPanel = document.getElementById('hits-panel');
const excerptPanel = document.getElementById('excerpt-panel');

for (const t of dataset.tickets) {
  const opt = document.createElement('option');
  opt.value = t.id;
  opt.textContent = `${t.id}（引用 ${t.diagnosticIds.length} 条）`;
  ticketSelect.appendChild(opt);
}
ticketSelect.value = 'T1-regression';

function renderAudit(audit, legacyMode) {
  auditPanel.className = `panel ${audit.pass ? 'audit-ok' : 'audit-bad'}`;
  const head = audit.pass
    ? '<span class="badge ok">审计通过</span>'
    : '<span class="badge bad">审计未通过</span>';
  const note = legacyMode
    ? '<p class="muted">当前为旧版缺陷实现的对照输出，预期被拦截；正常复核路径不会使用它。</p>'
    : '';
  const violations = audit.pass
    ? ''
    : `<ul class="violations">${audit.violations.map((v) => `<li>${escapeHtml(v)}</li>`).join('')}</ul>`;
  auditPanel.innerHTML = `
    ${head}
    <p>额外披露源码行数：<strong>${audit.extraDisclosedLines}</strong>（要求恒为 0）
    ｜实际披露：${audit.disclosedLineCount} 行</p>
    ${violations}${note}`;
}

function renderStats(res) {
  statsPanel.innerHTML = `
    <div class="metric-row">
      ${metric(res.stats.diagnosticCount, '去重后诊断数')}
      ${metric(res.stats.hitCount, '摘要命中数')}
      ${metric(res.stats.referencedUnitCount, '涉及单元')}
      ${metric(res.stats.disclosedLineCount, '披露原文行数')}
      ${metric(0, '额外披露行数（硬性要求）')}
    </div>`;
}

function metric(num, label) {
  return `<div class="metric"><div class="num">${num}</div><div class="label">${escapeHtml(label)}</div></div>`;
}

function renderHits(res) {
  const rows = res.hits
    .map(
      (h) => `<tr>
        <td>${escapeHtml(h.id)}</td>
        <td>${escapeHtml(h.unitId)}</td>
        <td>${escapeHtml(h.rule)}</td>
        <td>L${h.line}:C${h.column}</td>
        <td class="muted">窗口 L${h.window[0]}–L${h.window[1]}</td>
      </tr>`,
    )
    .join('');
  hitsPanel.innerHTML = `
    <table>
      <thead><tr><th>诊断</th><th>单元</th><th>规则</th><th>原始行列</th><th>获准窗口</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
}

function renderExcerpt(res) {
  const hitLinesByUnit = new Map();
  for (const h of res.hits) {
    if (!hitLinesByUnit.has(h.unitId)) hitLinesByUnit.set(h.unitId, new Set());
    hitLinesByUnit.get(h.unitId).add(h.line);
  }
  excerptPanel.innerHTML = res.units
    .map((u) => {
      const hitSet = hitLinesByUnit.get(u.unitId) || new Set();
      const pills = u.ranges.map(([lo, hi]) => `<span class="range-pill">L${lo}–L${hi}</span>`).join(' ');
      const rows = u.lines
        .map(
          (r) => `<tr class="${hitSet.has(r.line) ? 'hit-row' : ''}">
            <td>L${r.line}${hitSet.has(r.line) ? ' ●' : ''}</td>
            <td><pre class="code">${escapeHtml(r.text)}</pre></td>
          </tr>`,
        )
        .join('');
      return `<div class="unit-block">
        <div class="unit-head"><strong>${escapeHtml(u.unitId)}</strong>
          <span class="muted">${escapeHtml(u.name)}</span>${pills}</div>
        <table><tbody>${rows}</tbody></table>
      </div>`;
    })
    .join('') || '<p class="muted">空工单：无任何原文披露。</p>';
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}

function run() {
  const ticket = dataset.tickets.find((t) => t.id === ticketSelect.value);
  const radius = Number(radiusInput.value);
  const legacyMode = legacyToggle.checked;
  const res = legacyMode
    ? reviewTicketLegacy({ ticket, diagnostics: dataset.diagnostics, sources: dataset.sources, radius })
    : reviewTicket({ ticket, diagnostics: dataset.diagnostics, sources: dataset.sources, radius });
  const audit = auditResponse({
    response: res,
    diagnostics: dataset.diagnostics,
    sources: dataset.sources,
    radius,
  });
  renderAudit(audit, legacyMode);
  renderStats(res);
  renderHits(res);
  renderExcerpt(res);
}

runBtn.addEventListener('click', run);
radiusInput.addEventListener('change', run);
ticketSelect.addEventListener('change', run);
legacyToggle.addEventListener('change', run);
run();
