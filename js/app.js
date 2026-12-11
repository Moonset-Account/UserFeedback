// js/app.js — 页面交互；全部数据来自本地相对路径，无外部请求。
import { DraftLocator, buildUtf8Index, ingestSamples } from './locator.js';

const locator = new DraftLocator();
const $ = (id) => document.getElementById(id);
let lastForward = null; // 保存最近一次正向查询，用于“相反顺序再查”

function setStatus(el, text, kind = '') {
  el.textContent = text;
  el.className = `status ${kind}`.trim();
}

function setOutput(el, text, kind = '') {
  el.textContent = text;
  el.className = `output ${kind}`.trim();
}

function esc(v) {
  return String(v).replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
}

async function loadSamples() {
  const status = $('load-status');
  try {
    const res = await fetch('./data/samples.json', { cache: 'no-store' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const jsonText = await res.text();
    ingestSamples(locator, jsonText);
    renderAll();
    $('perf-btn').disabled = false;
    setStatus(status, `已加载 ${locator.listDrafts().length} 篇合成稿件`, 'ok');
  } catch (err) {
    setStatus(status, `加载失败：${err.message}（请用本地 HTTP 静态服务打开，勿用 file://）`, 'err');
  }
}

function renderAll() {
  renderDrafts();
  renderDraftSelect();
  renderDiagnostics();
  renderMarkers();
  renderBudget();
}

function renderDrafts() {
  const tbody = $('draft-table').querySelector('tbody');
  tbody.innerHTML = locator.listDrafts().map((d) => `
    <tr>
      <td>${esc(d.id)}</td>
      <td>${esc(d.machine)}</td>
      <td>${d.line}</td>
      <td>${d.byteLength}</td>
      <td>${d.columnCount}</td>
      <td>${d.invalidSequences}</td>
      <td>${d.markerCount}</td>
      <td>${d.decodedBytes}</td>
    </tr>`).join('');
}

function renderDraftSelect() {
  const sel = $('q-draft');
  const current = sel.value;
  sel.innerHTML = locator.listDrafts()
    .map((d) => `<option value="${esc(d.id)}">${esc(d.id)}</option>`).join('');
  if (current && locator.listDrafts().some((d) => d.id === current)) sel.value = current;
}

function renderDiagnostics() {
  const tbody = $('diag-table').querySelector('tbody');
  const rows = [];
  for (const d of locator.listDrafts()) {
    for (const m of locator.listMarkers(d.id)) {
      // 公开诊断只取白名单三字段
      const diag = locator.toDiagnostic(m.markerId);
      rows.push({ markerId: m.markerId, draftId: d.id, diag });
    }
  }
  tbody.innerHTML = rows.map((r) => `
    <tr data-marker="${esc(r.markerId)}">
      <td>${esc(r.diag.draft)}</td>
      <td>${r.diag.line}</td>
      <td>${r.diag.column}</td>
      <td><button type="button" class="secondary" data-back="${esc(r.markerId)}">定位回原始标记</button></td>
    </tr>`).join('');
}

function renderMarkers() {
  const tbody = $('marker-table').querySelector('tbody');
  const rows = [];
  for (const d of locator.listDrafts()) {
    for (const m of locator.listMarkers(d.id)) rows.push(m);
  }
  tbody.innerHTML = rows.map((m) => `
    <tr data-marker-row="${esc(m.markerId)}">
      <td>${esc(m.markerId)}</td>
      <td>${esc(m.draftId)}</td>
      <td>${m.byteOffset}</td>
      <td><span class="badge ok">已登记</span></td>
    </tr>`).join('');
}

function renderBudget() {
  const b = locator.budget();
  setOutput(
    $('budget-output'),
    JSON.stringify(b, null, 2) +
      `\n\n判定：实际解码 ${b.decodedBytes} 字节 / 行总长 ${b.lineLength} 字节；` +
      `查询（正${b.forwardQueries}次、反${b.reverseQueries}次）不增加解码量。`,
    b.exactOnePass ? 'ok' : 'err',
  );
}

function currentDraft() {
  const id = $('q-draft').value;
  if (!id) throw new Error('请先加载并选择稿件');
  return id;
}

function doForward() {
  const out = $('query-output');
  try {
    const draftId = currentDraft();
    const offset = Number($('q-offset').value);
    const { line, column } = locator.locate(draftId, offset);
    lastForward = { draftId, offset, line, column, at: new Date().toISOString() };
    setOutput(out,
      `正向定位（UTF-8 字节偏移 -> 行/UTF-16 列）\n` +
      JSON.stringify({ draft: draftId, line, column, query: { byteOffset: offset } }, null, 2), 'ok');
    renderBudget();
  } catch (err) {
    setOutput(out, `正向定位被拒绝：${err.message}`, 'err');
  }
}

function doReverseOrder() {
  const out = $('query-output');
  if (!lastForward) {
    setOutput(out, '请先执行一次正向定位，再验证相反顺序。', 'err');
    return;
  }
  try {
    // 模拟“同一单行查询顺序可逆转”：先做反向回到偏移，再重做正向，核对一致。
    const back = locator.locateBack(lastForward.draftId, lastForward.column);
    const again = locator.locate(lastForward.draftId, back.offset);
    const same = again.line === lastForward.line && again.column === lastForward.column &&
      back.offset === lastForward.offset;
    setOutput(out,
      `相反顺序核验（列 -> 字节偏移 -> 行/列）\n` +
      JSON.stringify({
        反向结果: { byteOffset: back.offset, markerIds: back.markerIds },
        重做正向: again,
        与首次一致: same,
      }, null, 2), same ? 'ok' : 'err');
    renderBudget();
  } catch (err) {
    setOutput(out, `相反顺序核验失败：${err.message}`, 'err');
  }
}

function doBack() {
  const out = $('query-output');
  try {
    const draftId = currentDraft();
    const column = Number($('q-column').value);
    const back = locator.locateBack(draftId, column);
    setOutput(out,
      `反向定位（UTF-16 列 -> 原始 UTF-8 字节偏移 / 标记）\n` +
      JSON.stringify({ draft: draftId, query: { column }, ...back }, null, 2), 'ok');
    renderBudget();
  } catch (err) {
    setOutput(out, `反向定位被拒绝：${err.message}`, 'err');
  }
}

function locateMarkerFromDiagnostic(markerId) {
  const out = $('locate-output');
  try {
    // 从公开诊断（只有行/列/稿号）出发反查内部标记
    const diag = locator.toDiagnostic(markerId);
    const back = locator.locateBack(diag.draft, diag.column);
    const found = back.markerIds.includes(markerId);
    setOutput(out,
      `公开诊断 -> 内部反查\n诊断: ${JSON.stringify(diag)}\n` +
      `原始字节偏移: ${back.offset}\n该位置标记: ${JSON.stringify(back.markerIds)}\n` +
      `调试点 ${markerId} 定位回原始标记：${found ? '成功' : '失败'}`,
      found ? 'ok' : 'err');
    document.querySelectorAll('tr[data-marker-row]').forEach((tr) => {
      tr.classList.toggle('highlight', tr.dataset.markerRow === markerId);
    });
    document.querySelectorAll('tr[data-marker]').forEach((tr) => {
      tr.classList.toggle('highlight', tr.dataset.marker === markerId);
    });
    renderBudget();
  } catch (err) {
    setOutput(out, `定位失败：${err.message}`, 'err');
  }
}

async function runPerfSelfCheck() {
  const status = $('load-status');
  setStatus(status, '性能自检运行中……');
  // 让出一帧以便状态渲染
  await new Promise((r) => setTimeout(r, 0));
  try {
    const enc = new TextEncoder();
    const alphabet = ['a', 'Z', '🙂', '😀', 'é', 'b̧', '#', '中', '𩸽'];
    const parts = [];
    let bytes = 0;
    while (bytes < 2 * 1024 * 1024) {
      const ch = alphabet[parts.length % alphabet.length];
      parts.push(ch);
      bytes += enc.encode(ch).length;
    }
    const input = enc.encode(parts.join(''));
    const t0 = performance.now();
    const idx = buildUtf8Index(input);
    const ms = performance.now() - t0;
    const ok = idx.decodedBytes === input.length && ms < 1000;
    setStatus(status,
      `2 MiB 合成大行：${input.length} 字节 / ${idx.columnCount} UTF-16 列，扫描 ${ms.toFixed(1)} ms，预算精确=${idx.decodedBytes === input.length}`,
      ok ? 'ok' : 'err');
  } catch (err) {
    setStatus(status, `性能自检失败：${err.message}`, 'err');
  }
}

$('load-btn').addEventListener('click', loadSamples);
$('perf-btn').addEventListener('click', runPerfSelfCheck);
$('forward-btn').addEventListener('click', doForward);
$('reverse-order-btn').addEventListener('click', doReverseOrder);
$('back-btn').addEventListener('click', doBack);
$('diag-table').addEventListener('click', (e) => {
  const btn = e.target.closest('button[data-back]');
  if (btn) locateMarkerFromDiagnostic(btn.dataset.back);
});

// 自动尝试加载，便于直接核验
loadSamples();
