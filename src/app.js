// =============================================================================
// app.js —— 页面入口编排：数据 -> 计划 -> 原生 ruby 排版 -> 自检 -> 导出
// 所有数据均为随题合成样例；所有处理在浏览器本地完成，无网络请求。
// =============================================================================

import { SAMPLE_DATA } from './data/sample.js';
import { buildExportPayloads, buildPlan, RUBY_CAP_ELEMENTS } from './ruby/core.js';
import { countDescendantElements, renderPlanToDom } from './ruby/render-dom.js';
import { downloadTextFile } from './ruby/download.js';
import { formatSelfCheckReport, runSelfChecks } from './ruby/selfcheck.js';

const readerEl = document.getElementById('reader');
const summaryEl = document.getElementById('render-summary');
const badgeEl = document.getElementById('budget-badge');
const reportEl = document.getElementById('selfcheck-report');
const toastEl = document.getElementById('toast');
const btnProof = document.getElementById('btn-proof');
const btnExportHtml = document.getElementById('btn-export-html');
const btnExportTxt = document.getElementById('btn-export-txt');
const btnCopyTxt = document.getElementById('btn-copy-txt');
const proofPanel = document.getElementById('proof-panel');
const proofMeta = document.getElementById('proof-meta');
const proofMount = document.getElementById('proof-table-mount');

// —— 1. 构建校验后的排版计划（公开授权是唯一渲染依据） ——
const plan = buildPlan(SAMPLE_DATA);
let payloads = null;

if (plan.ok) {
  renderPlanToDom(readerEl, plan);
  payloads = buildExportPayloads(plan);
} else {
  renderPlanToDom(readerEl, plan); // 渲染错误提示，不产出注音
  summaryEl.textContent = '数据校验未通过，已停止排版与导出';
}

const liveElementCount = countDescendantElements(readerEl);

// —— 2. 页面内自检 ——
const selfCheck = runSelfChecks({ data: SAMPLE_DATA, plan, payloads, liveElementCount });
reportEl.textContent = formatSelfCheckReport(selfCheck);
reportEl.classList.toggle('has-fail', !selfCheck.allPass);

badgeEl.textContent = `排版元素 ${liveElementCount} / ${RUBY_CAP_ELEMENTS}`;
badgeEl.classList.toggle('ok', plan.ok && liveElementCount <= RUBY_CAP_ELEMENTS);
badgeEl.classList.toggle('bad', !plan.ok || liveElementCount > RUBY_CAP_ELEMENTS);

if (plan.ok) {
  summaryEl.textContent =
    `${plan.stats.occurrences} 个复词出现位置 · 整词授权 ${plan.stats.whole} 处 · ` +
    `分读授权 ${plan.stats.split} 处 · #reader 后代元素 ${liveElementCount} 个`;
}

const exportDisabled = !plan.ok || !payloads;
btnExportHtml.disabled = exportDisabled;
btnExportTxt.disabled = exportDisabled;
btnCopyTxt.disabled = exportDisabled;

// —— 3. 轻提示 ——
let toastTimer = null;
function showToast(message) {
  toastEl.textContent = message;
  toastEl.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toastEl.classList.remove('show'), 2600);
}

// —— 4. 下载（纯本地 Blob，不发起网络请求） ——
btnExportHtml.addEventListener('click', () => {
  if (!payloads) return;
  downloadTextFile(payloads.html.filename, payloads.html.content, payloads.html.mime);
  showToast(`已在本地生成下载片段：${payloads.html.filename}`);
});

btnExportTxt.addEventListener('click', () => {
  if (!payloads) return;
  downloadTextFile(payloads.txt.filename, payloads.txt.content, payloads.txt.mime);
  showToast(`已在本地生成纯文本：${payloads.txt.filename}`);
});

// —— 5. 复制纯文本（localhost 为安全上下文；带降级方案） ——
async function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) {
    await navigator.clipboard.writeText(text);
    return true;
  }
  const textarea = document.createElement('textarea');
  textarea.value = text;
  textarea.style.position = 'fixed';
  textarea.style.opacity = '0';
  document.body.appendChild(textarea);
  textarea.select();
  let ok = false;
  try {
    ok = document.execCommand('copy');
  } catch {
    ok = false;
  }
  textarea.remove();
  return ok;
}

btnCopyTxt.addEventListener('click', async () => {
  if (!payloads) return;
  try {
    const ok = await copyText(payloads.txt.content);
    showToast(ok ? '公开纯文本已复制到剪贴板（每条读音仅一次、半角括号）' : '复制失败，请改用“下载纯文本”');
  } catch {
    showToast('复制被浏览器拒绝，请改用“下载纯文本”');
  }
});

// —— 6. 校对员视图：首次打开时才构建内部音表 DOM（默认页面保持精简） ——
let proofTableBuilt = false;

function buildProofTable() {
  if (proofTableBuilt) return;
  proofTableBuilt = true;

  const table = SAMPLE_DATA.internalTable;

  // 由计划反查每个音表键对应的授权位置（occ + 模式）。
  const positionsByKey = new Map();
  for (const paragraph of plan.paragraphs) {
    for (const seg of paragraph.segments) {
      if (seg.kind !== 'ruby') continue;
      if (!positionsByKey.has(seg.key)) positionsByKey.set(seg.key, []);
      positionsByKey.get(seg.key).push({ occ: seg.occ, mode: seg.mode });
    }
  }

  proofMeta.textContent =
    `内部音表 ${Object.keys(table).length} 个复词条目；公开授权 ${SAMPLE_DATA.grants.length} 条（按 occ 出现位置）；` +
    `其中分读 ${plan.stats.split} 处。下表内容不会进入任何下载文件。`;

  const tableEl = document.createElement('table');
  tableEl.className = 'internal-table';

  const thead = document.createElement('thead');
  const headRow = document.createElement('tr');
  for (const label of ['音表键', '复词', '整词读音（内部）', '两个单字读音（内部）', '内部异读 / 校对备注', '公开授权位置']) {
    const th = document.createElement('th');
    th.scope = 'col';
    th.textContent = label;
    headRow.appendChild(th);
  }
  thead.appendChild(headRow);
  tableEl.appendChild(thead);

  const tbody = document.createElement('tbody');
  for (const [key, entry] of Object.entries(table)) {
    const tr = document.createElement('tr');
    if (key === 'seibutsu') tr.className = 'is-current-seibutsu';

    const tdKey = document.createElement('td');
    tdKey.className = 'internal-only';
    tdKey.textContent = key;
    tr.appendChild(tdKey);

    const tdSurface = document.createElement('td');
    tdSurface.className = 'jp';
    tdSurface.textContent = entry.surface;
    tr.appendChild(tdSurface);

    const tdWhole = document.createElement('td');
    tdWhole.className = 'jp';
    tdWhole.textContent = entry.whole;
    tr.appendChild(tdWhole);

    const tdChars = document.createElement('td');
    tdChars.className = 'jp';
    tdChars.textContent = entry.chars.map((c) => `${c.char}=${c.reading}`).join('　/　');
    tr.appendChild(tdChars);

    const tdInternal = document.createElement('td');
    const altLine = document.createElement('div');
    altLine.className = 'internal-only';
    altLine.textContent = entry.altReadings.length ? `异读：${entry.altReadings.join('、')}` : '异读：无';
    tdInternal.appendChild(altLine);
    const noteLine = document.createElement('div');
    noteLine.textContent = entry.internalNote ?? '';
    tdInternal.appendChild(noteLine);
    tr.appendChild(tdInternal);

    const tdGrant = document.createElement('td');
    const positions = positionsByKey.get(key) ?? [];
    if (positions.length === 0) {
      tdGrant.textContent = '（节选未出现）';
    } else {
      for (const pos of positions) {
        const span = document.createElement('span');
        span.className = pos.mode === 'split' ? 'mode-split' : 'mode-whole';
        span.textContent = `${pos.occ} · ${pos.mode === 'split' ? '分读' : '整词'}；`;
        tdGrant.appendChild(span);
        tdGrant.appendChild(document.createElement('br'));
      }
    }
    tr.appendChild(tdGrant);

    tbody.appendChild(tr);
  }
  tableEl.appendChild(tbody);
  proofMount.appendChild(tableEl);
}

btnProof.addEventListener('click', () => {
  const willOpen = proofPanel.hidden;
  if (willOpen) buildProofTable();
  proofPanel.hidden = !willOpen;
  btnProof.setAttribute('aria-pressed', String(willOpen));
  btnProof.textContent = willOpen ? '收起内部音表' : '校对员视图：内部音表';
  if (willOpen) proofPanel.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
});

// —— 7. 仅供自动化浏览器核验读取的应用句柄（不参与任何导出） ——
window.RubyReaderApp = Object.freeze({
  data: SAMPLE_DATA,
  plan,
  payloads,
  selfCheck,
  liveElementCount,
  downloadTextFile
});
